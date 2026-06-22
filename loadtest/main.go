// Package main implements a minimal HTTP load tester for the
// /api/v1/logs endpoint.
//
// Usage:
//
//   go run ./ops/loadtest/ \
//     -url http://localhost:6010/api/v1/logs \
//     -rate 500 \
//     -duration 30s \
//     -batch 50
//
// Output: prints latency percentiles (p50/p95/p99), throughput,
// and response status counts. Exits 0 on success, 1 if any 5xx.
//
// We wrote this in Go instead of using k6/vegeta because those
// binaries are not always available in CI environments. The 200-line
// implementation here gives us deterministic results on any
// machine with `go` installed.
package main

import (
	"bytes"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"sort"
	"sync"
	"time"
)

type result struct {
	latency time.Duration
	status  int
}

type stats struct {
	mu          sync.Mutex
	total       int64
	ok          int64 // 2xx
	rateLimited int64 // 429
	clientErr   int64 // 4xx (other)
	serverErr   int64 // 5xx
	latencies   []time.Duration
}

func (s *stats) record(r result) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.total++
	switch {
	case r.status >= 200 && r.status < 300:
		s.ok++
	case r.status == 429:
		s.rateLimited++
	case r.status >= 400 && r.status < 500:
		s.clientErr++
	case r.status >= 500:
		s.serverErr++
	}
	// Sample at most 10k latencies to bound memory; representative
	// sample is fine for p50/p95/p99 estimates.
	if len(s.latencies) < 10000 {
		s.latencies = append(s.latencies, r.latency)
	}
}

func main() {
	url := flag.String("url", "http://localhost:6010/api/v1/logs", "endpoint to hammer")
	rate := flag.Int("rate", 100, "target requests per second")
	duration := flag.Duration("duration", 10*time.Second, "test duration")
	batch := flag.Int("batch", 10, "entries per POST (matches the API contract)")
	concurrency := flag.Int("c", 32, "concurrent workers")
	method := flag.String("method", "POST", "HTTP method")
	flag.Parse()

	body := sampleBatch(*batch)
	s := &stats{latencies: make([]time.Duration, 0, 10000)}
	tr := &http.Transport{
		MaxIdleConns:        *concurrency * 2,
		MaxIdleConnsPerHost: *concurrency * 2,
		IdleConnTimeout:     30 * time.Second,
	}
	client := &http.Client{Transport: tr, Timeout: 10 * time.Second}

	stopCh := make(chan struct{})
	go func() {
		time.Sleep(*duration)
		close(stopCh)
	}()
	// Per-worker tick interval: each worker fires ~rate/concurrency
	// requests per second. To not skew timing under high concurrency,
	// we just sleep between requests.
	interval := time.Duration(int64(time.Second) * int64(*concurrency) / int64(*rate))
	if interval < time.Millisecond {
		interval = time.Millisecond
	}

	var wg sync.WaitGroup
	for i := 0; i < *concurrency; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			ticker := time.NewTicker(interval)
			defer ticker.Stop()
			for {
				select {
				case <-stopCh:
					return
				case <-ticker.C:
				}
				fire(client, *method, *url, body, s)
			}
		}()
	}
	wg.Wait()

	report(s, *duration)
	if s.serverErr > 0 {
		os.Exit(1)
	}
}

func fire(client *http.Client, method, url string, body []byte, s *stats) {
	start := time.Now()
	req, err := http.NewRequest(method, url, bytes.NewReader(body))
	if err != nil {
		s.record(result{latency: time.Since(start), status: 0})
		return
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := client.Do(req)
	if err != nil {
		s.record(result{latency: time.Since(start), status: 0})
		return
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
	s.record(result{latency: time.Since(start), status: resp.StatusCode})
}

func report(s *stats, elapsed time.Duration) {
	s.mu.Lock()
	defer s.mu.Unlock()
	sort.Slice(s.latencies, func(i, j int) bool { return s.latencies[i] < s.latencies[j] })
	pct := func(p float64) time.Duration {
		if len(s.latencies) == 0 {
			return 0
		}
		i := int(float64(len(s.latencies)) * p / 100)
		if i >= len(s.latencies) {
			i = len(s.latencies) - 1
		}
		return s.latencies[i]
	}
	elapsedSec := elapsed.Seconds()
	if elapsedSec < 0.001 {
		elapsedSec = 0.001
	}
	rps := float64(s.total) / elapsedSec
	fmt.Printf("\n=== Load test results ===\n")
	fmt.Printf("Elapsed:          %s\n", elapsed.Round(time.Millisecond))
	fmt.Printf("Throughput:       %.0f req/s\n", rps)
	fmt.Printf("Total requests:   %d\n", s.total)
	fmt.Printf("  2xx:            %d (%.1f%%)\n", s.ok, 100*float64(s.ok)/float64(s.total))
	fmt.Printf("  429:            %d (%.1f%%)\n", s.rateLimited, 100*float64(s.rateLimited)/float64(s.total))
	fmt.Printf("  4xx (other):    %d (%.1f%%)\n", s.clientErr, 100*float64(s.clientErr)/float64(s.total))
	fmt.Printf("  5xx:            %d (%.1f%%)\n", s.serverErr, 100*float64(s.serverErr)/float64(s.total))
	if len(s.latencies) > 0 {
		fmt.Printf("Latency:\n")
		fmt.Printf("  p50:  %s\n", pct(50).Round(time.Millisecond))
		fmt.Printf("  p95:  %s\n", pct(95).Round(time.Millisecond))
		fmt.Printf("  p99:  %s\n", pct(99).Round(time.Millisecond))
		fmt.Printf("  max:  %s\n", s.latencies[len(s.latencies)-1].Round(time.Millisecond))
	}
}

func sampleBatch(size int) []byte {
	entries := make([]map[string]any, size)
	for i := 0; i < size; i++ {
		entries[i] = map[string]any{
			"level":          "info",
			"service":        "loadtest",
			"message":        "load test event",
			"transaction_id": fmt.Sprintf("tx-load-%d", i),
		}
	}
	b, _ := json.Marshal(entries)
	return b
}
