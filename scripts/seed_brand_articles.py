#!/usr/bin/env python3
"""Seeds sample Magazine articles featuring Colombian brands from the catalog.

Idempotent: upsert by slug (does not duplicate nor overwrite views/createdAt).
Before writing it checks that every cited /producto/<slug> exists and is active,
and that every cover is in uploads/.

    python3 ops/scripts/seed_brand_articles.py            # dry-run
    python3 ops/scripts/seed_brand_articles.py --apply
"""
import argparse
import os
import re
import sys
from datetime import datetime, timezone

from pymongo import MongoClient

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
AUTHOR = 'Equipo GLAMOUR'
SERIES = 'hecho-en-colombia'


def figure(src, alt, caption):
    return f'<figure><img src="{src}" alt="{alt}"><figcaption>{caption}</figcaption></figure>'


def product_link(slug, name):
    return f'<a href="/producto/{slug}">{name}</a>'


def brand_link(name):
    return f'<a href="/catalogo?marca={name.replace(" ", "%20")}">{name}</a>'


ARTICLES = [
    {
        'slug': 'marcas-de-belleza-colombianas-que-tienes-que-conocer',
        'title': 'Hecho en Colombia: 8 marcas de belleza que tienes que conocer',
        'category': 'Guías',
        'tags': [SERIES, 'marcas', 'guia'],
        'cover': '/uploads/f159477c9bf848368052fc0bc38975bd.webp',
        'publishedAt': datetime(2026, 9, 24, 14, 0, tzinfo=timezone.utc),
        'excerpt': 'Skincare, maquillaje, cabello y accesorios: un recorrido por las marcas colombianas que tenemos en tienda y el producto con el que te recomendamos empezar en cada una.',
        'body': ''.join([
            '<p>La belleza que se hace en Colombia tiene algo en común: fórmulas pensadas para nuestro clima, precios que se sienten cercanos y marcas que conversan con su comunidad. Reunimos ocho de las que tenemos en GLAMOUR y, para cada una, el producto con el que te sugerimos empezar.</p>',
            '<h2>1. Elaya — skincare para todos los días</h2>',
            f'<p>Si estás armando tu primera rutina, {brand_link("Elaya")} tiene lo básico bien resuelto. Empieza por su {product_link("balsamo-desmaquillante-elaya", "Bálsamo Desmaquillante")}, a base de aceites y vitamina C, que retira el maquillaje sin dejar la piel tirante.</p>',
            '<h2>2. Atenea Profesional — maquillaje de artista</h2>',
            f'<p>{brand_link("Atenea Profesional")} habla el idioma de los maquilladores. Su colaboración más ambiciosa es la {product_link("paleta-atenea-x-ferrazzo-discover-your-editorial-side-atenea-profesional", "Paleta Atenea x Ferrazzo")}, con 24 tonos para looks editoriales.</p>',
            figure('/uploads/f159477c9bf848368052fc0bc38975bd.webp', 'Paleta Atenea x Ferrazzo de 24 tonos', 'Paleta Atenea x Ferrazzo: Discover Your Editorial Side.'),
            '<h2>3. Lula Beauty — color y glow a buen precio</h2>',
            f'<p>{brand_link("Lula Beauty")} es perfecta para jugar. Su {product_link("tinta-para-labios-y-mejillas-lula-beauty", "Tinta para labios y mejillas")} resuelve el color de todo el rostro con un solo producto.</p>',
            '<h2>4. Origen Botánico — cuidado capilar nutritivo</h2>',
            f'<p>En {brand_link("Origen Botánico")} manda la nutrición. El {product_link("tratamiento-jalea-real-origen-botanico", "Tratamiento Jalea Real")} combina jalea real, miel y provitamina B5 para cabellos opacos.</p>',
            '<h2>5. Click Hair — ingredientes de despensa</h2>',
            f'<p>Miel, leche, ají: {brand_link("Click Hair")} trae ingredientes conocidos al cuidado del cabello. Si usas plancha o secador, su {product_link("termoprotector-bifasico-leche-y-miel-click-hair", "Termoprotector Bifásico Leche y Miel")} es imprescindible.</p>',
            '<h2>6. Anik Makeup — herramientas que se ven bonitas</h2>',
            f'<p>Brochas, cepillos y cosmetiqueras con diseño: eso es {brand_link("Anik Makeup")}. Nuestro favorito es el {product_link("gel-fijador-de-cejas-freeze-babes-anik-makeup", "Gel Fijador de Cejas Freeze Babes")}, con aceite de ricino y ácido hialurónico.</p>',
            '<h2>7. Prosa — la mirada, resuelta</h2>',
            f'<p>{brand_link("Prosa")} se especializa en ojos: pestañinas, delineadores y accesorios. Su {product_link("delineador-clasico-negro-prosa-colombia", "Delineador Clásico Negro")} con punta de pincel permite trazos finos y controlados.</p>',
            '<h2>8. Milagros Beauty — perfume para el cabello y orden</h2>',
            f'<p>{brand_link("Milagros Beauty")} mezcla fragancia y practicidad. Su {product_link("mini-perfume-capilar-y-corporal-martina-notas-frutales-y-dulces-milagros-beauty", "Mini Perfume Capilar y Corporal Martina")} cabe en cualquier bolso.</p>',
            '<blockquote>Comprar marcas locales también es una forma de cuidarte: productos pensados para tu clima, tu piel y tu bolsillo.</blockquote>',
            '<p>¿Quieres profundizar? En esta misma serie encontrarás rutinas completas con cada una de estas marcas.</p>',
        ]),
    },
    {
        'slug': 'rutina-de-doble-limpieza-con-elaya',
        'title': 'Doble limpieza paso a paso con Elaya',
        'category': 'Skincare',
        'tags': [SERIES, 'elaya', 'skincare', 'rutina'],
        'cover': '/uploads/fdc82cae7a0045ba96967fa0e3c9c5be.jpg',
        'publishedAt': datetime(2026, 9, 22, 14, 0, tzinfo=timezone.utc),
        'excerpt': 'El método que cambia cómo se siente tu piel en la noche: primero un limpiador oleoso, después uno acuoso, y a hidratar. Te lo explicamos con productos de Elaya.',
        'body': ''.join([
            '<p>La doble limpieza nace de una idea sencilla: lo que es graso se disuelve con grasa y lo que es acuoso, con agua. El protector solar, la base y el sebo del día necesitan un primer paso oleoso; el sudor y las impurezas, un segundo paso con espuma. Así lo armamos con Elaya.</p>',
            '<h2>Paso 1: disolver el maquillaje</h2>',
            f'<p>Con la piel seca, masajea una porción del {product_link("balsamo-desmaquillante-elaya", "Bálsamo Desmaquillante")} durante un minuto. Al añadir un poco de agua emulsiona y se retira sin frotar. Si prefieres algo más ligero, el {product_link("agua-micelar-pomos-de-algodon-elaya", "Agua Micelar con pomos de algodón")} captura las impurezas con micelas.</p>',
            figure('/uploads/fdc82cae7a0045ba96967fa0e3c9c5be.jpg', 'Bálsamo desmaquillante Elaya', 'El bálsamo se aplica sobre la piel seca y emulsiona con agua.'),
            '<h2>Paso 2: limpiar la piel</h2>',
            f'<p>Ahora sí, una espuma. La {product_link("espuma-limpiadora-hidratante-elaya", "Espuma Limpiadora Hidratante")} es cremosa y ligera; la {product_link("espuma-bifasica-limpiadora-elaya", "Espuma Bifásica Limpiadora")} aporta vitamina E. Enjuaga con agua tibia, nunca caliente.</p>',
            '<h2>Paso 3: sellar la hidratación</h2>',
            f'<p>Con la piel todavía un poco húmeda aplica la {product_link("crema-facial-hidratante-avanzada-elaya", "Crema Facial Hidratante Avanzada")}, que contiene ceramidas para reforzar la barrera cutánea.</p>',
            '<h3>¿Cada cuánto?</h3>',
            '<ul><li>Noche: siempre que hayas usado maquillaje o protector solar.</li><li>Mañana: basta con el paso 2.</li><li>Piel sensible: reduce el masaje del paso 1 y usa agua tibia.</li></ul>',
            '<blockquote>La doble limpieza no se trata de limpiar más fuerte, sino de limpiar mejor.</blockquote>',
        ]),
    },
    {
        'slug': 'glow-a-la-colombiana-iluminadores-y-rubores',
        'title': 'Glow a la colombiana: iluminadores y rubores de Lula Beauty y Atenea',
        'category': 'Maquillaje',
        'tags': [SERIES, 'lula-beauty', 'atenea-profesional', 'glow'],
        'cover': '/uploads/9ddd51f8eb5b4feba6aecd5eb7ad1303.jpg',
        'publishedAt': datetime(2026, 9, 19, 14, 0, tzinfo=timezone.utc),
        'excerpt': 'Piel jugosa sin exceso de brillo: dónde aplicar el iluminador, cómo combinarlo con el rubor y qué textura elegir según tu tipo de piel.',
        'body': ''.join([
            '<p>El efecto glow bien hecho parece que viene de adentro. El truco está en tres decisiones: la textura, el lugar y la cantidad. Te lo mostramos con dos marcas colombianas que lo dominan.</p>',
            '<h2>Elige la textura según tu piel</h2>',
            '<table><thead><tr><th>Tipo de piel</th><th>Textura</th><th>Por qué</th></tr></thead><tbody>'
            '<tr><td>Grasa o mixta</td><td>Polvo compacto</td><td>No suma humedad ni se desliza con el calor.</td></tr>'
            '<tr><td>Seca o normal</td><td>Crema o barra</td><td>Se funde con la piel y no marca textura.</td></tr>'
            '<tr><td>Madura</td><td>Crema, poca cantidad</td><td>Evita que el brillo resalte líneas.</td></tr>'
            '</tbody></table>',
            '<h2>Para polvo: Lula Beauty</h2>',
            f'<p>El {product_link("iluminador-glaseado-lula-beauty", "Iluminador Glaseado")} da un acabado suave que se ve fresco desde cualquier ángulo. Combínalo con el {product_link("rubor-satinado-lula-beauty", "Rubor satinado")} de la misma marca, aplicado en la parte alta de las mejillas y difuminado hacia la sien.</p>',
            figure('/uploads/9ddd51f8eb5b4feba6aecd5eb7ad1303.jpg', 'Iluminador Glaseado Lula Beauty', 'Iluminador Glaseado de Lula Beauty.'),
            '<h2>Para crema: Atenea Profesional</h2>',
            f'<p>El {product_link("iluminador-en-stick-sublime-atenea-profesional", "Iluminador en Stick Sublime")} se aplica directo y se difumina con los dedos. Si prefieres un compacto de brillo más vibrante, el {product_link("iluminador-compacto-sublime-atenea-profesional", "Iluminador Compacto Sublime")} tiene una textura fina que no marca poros. Para el bolso, el {product_link("iluminador-cremoso-en-barra-travel-size-atenea-profesional", "Iluminador Cremoso en Barra Travel Size")}.</p>',
            '<h2>Dónde aplicarlo</h2>',
            '<ol><li>Parte alta del pómulo, en forma de C hacia la sien.</li><li>Arco de cupido.</li><li>Un toque en el lagrimal.</li><li>Puente de la nariz, solo si tu piel no es grasa.</li></ol>',
            '<blockquote>Menos es más: construye el brillo en capas finas en lugar de una sola capa intensa.</blockquote>',
        ]),
    },
    {
        'slug': 'cuidado-capilar-con-miel-aji-y-jalea-real',
        'title': 'Miel, ají y jalea real: el cuidado capilar colombiano',
        'category': 'Cabello',
        'tags': [SERIES, 'click-hair', 'origen-botanico', 'cabello'],
        'cover': '/uploads/e8bc5525fa7c4dafa32f709afe30ba59.jpg',
        'publishedAt': datetime(2026, 9, 16, 14, 0, tzinfo=timezone.utc),
        'excerpt': 'Click Hair y Origen Botánico apuestan por ingredientes que conocemos de la cocina. Cómo elegir según lo que tu cabello necesita: brillo, control de grasa o reparación.',
        'body': ''.join([
            '<p>No todos los cabellos piden lo mismo. Antes de comprar, identifica tu prioridad: ¿le falta brillo?, ¿se engrasa rápido?, ¿está maltratado por el calor o los químicos? Dos marcas colombianas tienen una respuesta para cada caso.</p>',
            '<h2>Si le falta brillo: miel</h2>',
            f'<p>La línea de miel de {brand_link("Click Hair")} funciona como un ritual completo: el {product_link("shampoo-de-miel-brillo-intenso-click-hair", "Shampoo de Miel Brillo Intenso")} limpia sin resecar, el {product_link("acondicionador-de-miel-click-hair", "Acondicionador de Miel")} suaviza y la {product_link("mascarilla-de-miel-brillo-intenso-click-hair", "Mascarilla de Miel Brillo Intenso")} ayuda a sellar la cutícula una o dos veces por semana.</p>',
            figure('/uploads/e8bc5525fa7c4dafa32f709afe30ba59.jpg', 'Mascarilla de miel Click Hair', 'Mascarilla de Miel Brillo Intenso de Click Hair.'),
            '<h2>Si se engrasa rápido: ají</h2>',
            f'<p>El {product_link("shampoo-de-aji-click-hair", "Shampoo de Ají")} combina ají, limón y café para controlar la grasa del cuero cabelludo. Aplícalo solo en la raíz y deja que la espuma limpie las puntas al enjuagar.</p>',
            '<h2>Si está maltratado: jalea real y plex</h2>',
            f'<p>En {brand_link("Origen Botánico")}, el {product_link("tratamiento-jalea-real-origen-botanico", "Tratamiento Jalea Real")} aporta aminoácidos y provitamina B5. Para cabellos procesados, el {product_link("tratamiento-intensivo-plex-origen-botanico", "Tratamiento intensivo plex")} de aguacate, banano y argán se usa como pre-shampoo, tratamiento o acondicionador.</p>',
            '<h2>Nunca sin protector térmico</h2>',
            f'<p>Si usas secador o plancha, aplica antes el {product_link("termoprotector-bifasico-leche-y-miel-click-hair", "Termoprotector Bifásico Leche y Miel")}. Agita, rocía a medio largo y puntas, y peina antes de aplicar calor.</p>',
            '<blockquote>El mejor tratamiento es el que usas con constancia: elige uno y dale al menos cuatro semanas.</blockquote>',
        ]),
    },
    {
        'slug': 'cejas-y-pestanas-con-anik-makeup-y-prosa',
        'title': 'Mirada definida: cejas y pestañas con Anik Makeup y Prosa',
        'category': 'Maquillaje',
        'tags': [SERIES, 'anik-makeup', 'prosa', 'ojos'],
        'cover': '/uploads/1e754b21f7614f0ebdb8c6f4cf691743.jpg',
        'publishedAt': datetime(2026, 9, 13, 14, 0, tzinfo=timezone.utc),
        'excerpt': 'Cinco minutos, cinco productos: la rutina de ojos para el día a día, desde peinar las cejas hasta separar cada pestaña.',
        'body': ''.join([
            '<p>Una mirada definida enmarca todo el rostro, incluso sin sombras. Esta rutina toma cinco minutos y usa herramientas de dos marcas colombianas especializadas.</p>',
            '<h2>1. Cejas en su lugar</h2>',
            f'<p>Peina los vellos hacia arriba con el {product_link("gel-fijador-de-cejas-freeze-babes-anik-makeup", "Gel Fijador de Cejas Freeze Babes")} de {brand_link("Anik Makeup")}. Su fórmula con aceite de ricino fija cada vello sin dejarlo acartonado.</p>',
            figure('/uploads/1e754b21f7614f0ebdb8c6f4cf691743.jpg', 'Gel fijador de cejas Freeze Babes', 'Freeze Babes de Anik Makeup: cejas peinadas todo el día.'),
            '<h2>2. Encrespa antes de la pestañina</h2>',
            f'<p>Con el {product_link("encrespador-con-repuesto-prosa-colombia", "Encrespador con repuesto")} de {brand_link("Prosa")}, presiona en la base durante cinco segundos y luego en la mitad. Nunca después de la pestañina: las pestañas se quiebran.</p>',
            '<h2>3. Delineado fino</h2>',
            f'<p>El {product_link("delineador-clasico-negro-prosa-colombia", "Delineador Clásico Negro")} tiene punta de pincel: apóyalo pegado a la raíz de las pestañas y traza en pequeños toques de adentro hacia afuera.</p>',
            '<h2>4. Pestañina y separación</h2>',
            f'<p>Aplica la {product_link("profesional-silicon-azul-prosa-colombia", "Pestañina Profesional Silicón Azul")} en zigzag desde la raíz. Si se forman grumos, pasa el {product_link("separador-de-pestanas-prosa-colombia", "Separador de Pestañas")} antes de que seque.</p>',
            '<h3>Error frecuente</h3>',
            '<p>Aplicar varias capas de pestañina con el producto ya seco. Si quieres más volumen, aplica la segunda capa en los primeros 30 segundos.</p>',
        ]),
    },
    {
        'slug': 'neceser-ideal-perfumes-capilares-y-organizadores',
        'title': 'El neceser ideal: perfumes capilares y organizadores de Milagros Beauty',
        'category': 'Accesorios',
        'tags': [SERIES, 'milagros-beauty', 'accesorios', 'viaje'],
        'cover': '/uploads/63be92d47dbb40e2a4dbd500229a61d6.png',
        'publishedAt': datetime(2026, 9, 10, 14, 0, tzinfo=timezone.utc),
        'excerpt': 'Qué llevar en el bolso para retocarte en la tarde sin cargar media tienda: la lista corta, en formatos mini.',
        'body': ''.join([
            '<p>El neceser perfecto es el que te deja resolver cualquier imprevisto sin pesar más que tu billetera. La clave: formatos mini, productos multiuso y un organizador que no se desarme dentro del bolso.</p>',
            '<h2>El organizador</h2>',
            f'<p>Los organizadores de {brand_link("Milagros Beauty")} vienen en {product_link("organizador-rosado-milagros-beauty", "rosado")}, {product_link("organizador-morado-milagros-beauty", "morado")} y {product_link("organizador-beige-milagros-beauty", "beige")}. Elige uno de un color que encuentres fácil dentro del bolso.</p>',
            figure('/uploads/63be92d47dbb40e2a4dbd500229a61d6.png', 'Organizador morado Milagros Beauty', 'Organizador de Milagros Beauty.'),
            '<h2>Perfume para el cabello</h2>',
            f'<p>Un perfume capilar refresca el cabello a media tarde sin volver a lavarlo. El {product_link("mini-perfume-capilar-y-corporal-martina-notas-frutales-y-dulces-milagros-beauty", "Mini Perfume Martina")} tiene notas frutales y dulces. Si no sabes cuál aroma elegir, el {product_link("kit-mini-perfumes-x-4-milagros-beauty", "Kit Mini Perfumes x 4")} te deja probar varios.</p>',
            '<h2>La lista corta</h2>',
            f'<ul><li>Un multiuso de color: la {product_link("tinta-para-labios-y-mejillas-lula-beauty", "Tinta para labios y mejillas")} de Lula Beauty.</li>'
            f'<li>Un bálsamo labial: el {product_link("peptide-lip-balm-travel-size-atenea-profesional", "Peptide Lip Balm Travel Size")} de Atenea.</li>'
            '<li>Un perfume capilar en formato mini.</li>'
            '<li>Pinzas o un clip para recoger el cabello.</li></ul>',
            '<blockquote>Si un producto no lo usaste en la última semana, sácalo del neceser.</blockquote>',
        ]),
    },
]

PRODUCT_LINK_RE = re.compile(r'href="/producto/([a-z0-9-]+)"')


def validate(db):
    errors = []
    for a in ARTICLES:
        if not os.path.isfile(os.path.join(ROOT, a['cover'].lstrip('/'))):
            errors.append(f"{a['slug']}: cover does not exist {a['cover']}")
        for s in set(PRODUCT_LINK_RE.findall(a['body'])):
            p = db.products.find_one({'slug': s}, {'isActive': 1, 'showOnline': 1})
            if not p:
                errors.append(f"{a['slug']}: nonexistent product {s}")
            elif p.get('isActive') is False or p.get('showOnline') is False:
                errors.append(f"{a['slug']}: hidden product {s}")
    return errors


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--apply', action='store_true', help='writes to the database (dry-run by default)')
    ap.add_argument('--uri', default=os.environ.get('MONGODB_URI', 'mongodb://localhost:27017/glamour'))
    ap.add_argument('--db', default=os.environ.get('MONGODB_NAME', 'glamour'))
    args = ap.parse_args()

    db = MongoClient(args.uri)[args.db]
    errors = validate(db)
    if errors:
        print('Validation failed:', *errors, sep='\n  ')
        return 1

    now = datetime.now(timezone.utc)
    for a in ARTICLES:
        exists = db.articles.find_one({'slug': a['slug']}, {'_id': 1})
        action = 'updates' if exists else 'creates'
        print(f"[{'APPLY' if args.apply else 'DRY'}] {action}: {a['slug']} ({len(set(PRODUCT_LINK_RE.findall(a['body'])))} products)")
        if not args.apply:
            continue
        doc = {
            **a,
            'author': AUTHOR,
            'status': 'published',
            'seoTitle': a['title'],
            'seoDescription': a['excerpt'][:160],
            'updatedAt': now,
        }
        db.articles.update_one(
            {'slug': a['slug']},
            {'$set': doc, '$setOnInsert': {'views': 0, 'createdAt': now}},
            upsert=True,
        )
    if not args.apply:
        print('Dry-run: nothing written. Use --apply.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
