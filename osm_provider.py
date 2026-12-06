"""Consulta pública ao OpenStreetMap via Nominatim e Overpass.
Respeita limites conservadores, importa somente dados de estabelecimentos e
nunca presume consentimento para contato ou compartilhamento.
"""
import json
import re
import urllib.parse
import urllib.request
import urllib.error
import unicodedata

USER_AGENT = "VertikaLeadHunter/1.0 (OpenStreetMap public-data integration)"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
PHOTON_URL = "https://photon.komoot.io/api/"

CATEGORY_TAGS = {
    "restaurante": ('amenity', 'restaurant'),
    "bar": ('amenity', 'bar'),
    "caf": ('amenity', 'cafe'),
    "salão": ('shop', 'beauty'),
    "beleza": ('shop', 'beauty'),
    "clínica": ('amenity', 'clinic'),
    "academia": ('leisure', 'fitness_centre'),
    "pet": ('shop', 'pet'),
    "oficina": ('shop', 'car_repair'),
    "imobiliária": ('office', 'estate_agent'),
    "advocacia": ('office', 'lawyer'),
    "loja": ('shop', None),
    "escritório": ('office', None),
}

def _get_json(url, timeout=30):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json"
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("OpenStreetMap respondeu HTTP {}.".format(exc.code)) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError("Não foi possível conectar ao serviço de mapas.") from exc

def _fold(value):
    value = unicodedata.normalize('NFKD', str(value or ''))
    return ''.join(ch for ch in value if not unicodedata.combining(ch)).casefold().strip()

# Coordenadas de referência para contingência quando os geocodificadores
# públicos estiverem indisponíveis. A busca continua limitada ao raio definido.
CITY_FALLBACKS = {
    'sao paulo': (-23.5505, -46.6333),
    'rio de janeiro': (-22.9068, -43.1729),
    'belo horizonte': (-19.9167, -43.9345),
    'brasilia': (-15.7939, -47.8828),
    'curitiba': (-25.4284, -49.2733),
    'porto alegre': (-30.0346, -51.2177),
    'salvador': (-12.9777, -38.5016),
    'recife': (-8.0476, -34.8770),
    'fortaleza': (-3.7319, -38.5267),
    'manaus': (-3.1190, -60.0217),
    'belem': (-1.4558, -48.4902),
    'goiania': (-16.6869, -49.2648),
    'florianopolis': (-27.5954, -48.5480),
    'vitoria': (-20.3155, -40.3128),
    'natal': (-5.7793, -35.2009),
    'joao pessoa': (-7.1195, -34.8450),
    'maceio': (-9.6498, -35.7089),
    'aracaju': (-10.9472, -37.0731),
    'teresina': (-5.0892, -42.8016),
    'campo grande': (-20.4697, -54.6201),
    'cuiaba': (-15.6014, -56.0979),
    'palmas': (-10.1840, -48.3336),
    'boa vista': (2.8235, -60.6758),
    'macapa': (0.0349, -51.0694),
    'rio branco': (-9.9754, -67.8249),
    'porto velho': (-8.7612, -63.9004),
}

def _geocode(city, state):
    query = ', '.join(x for x in (city, state, 'Brasil') if x)
    photon_url = PHOTON_URL + '?' + urllib.parse.urlencode({'q': query, 'limit': 1, 'lang': 'pt'})
    try:
        result = _get_json(photon_url, timeout=15)
        features = result.get('features') or []
        if features:
            coordinates = features[0].get('geometry', {}).get('coordinates') or []
            if len(coordinates) >= 2:
                return float(coordinates[1]), float(coordinates[0])
    except (RuntimeError, ValueError, TypeError, KeyError):
        pass

    url = NOMINATIM_URL + '?' + urllib.parse.urlencode({
        'q': query, 'format': 'jsonv2', 'limit': 1, 'countrycodes': 'br'
    })
    try:
        rows = _get_json(url, timeout=15)
        if rows:
            row = rows[0]
            return float(row['lat']), float(row['lon'])
    except (RuntimeError, ValueError, TypeError, KeyError, IndexError):
        pass

    normalized_city = _fold(city)
    for known_city, coordinates in CITY_FALLBACKS.items():
        if normalized_city == known_city or normalized_city.startswith(known_city + ','):
            return coordinates

    raise RuntimeError(
        'Os serviços públicos de localização estão indisponíveis para esta cidade. '
        'Tente novamente mais tarde ou informe o nome do município sem abreviações.'
    )

def search_osm(category, city, state="", limit=100):
    """Retorna estabelecimentos OSM próximos ao centro da cidade informada."""
    category = str(category or "").strip()
    city = str(city or "").strip()
    state = str(state or "").strip()
    if not category or not city:
        raise RuntimeError("Informe o segmento e a cidade.")
    lat, lon = _geocode(city, state)
    radius = 12000
    key, value = ("", "")
    lowered = category.casefold()
    for token, pair in CATEGORY_TAGS.items():
        if token in lowered:
            key, value = pair
            break
    if not key:
        # Categorias livres: busca estabelecimentos nomeados em tags comerciais.
        selectors = [
            'node(around:{r},{lat},{lon})[name][shop];',
            'way(around:{r},{lat},{lon})[name][shop];',
            'node(around:{r},{lat},{lon})[name][office];',
            'way(around:{r},{lat},{lon})[name][office];',
            'node(around:{r},{lat},{lon})[name][amenity~"restaurant|cafe|bar|clinic|pharmacy|bank"];',
            'way(around:{r},{lat},{lon})[name][amenity~"restaurant|cafe|bar|clinic|pharmacy|bank"];'
        ]
    else:
        selector = '["{}"{}]'.format(key, '="' + value + '"' if value else '')
        selectors = [
            'node(around:{r},{lat},{lon})[name]{tag};'.format(r=radius, lat=lat, lon=lon, tag=selector),
            'way(around:{r},{lat},{lon})[name]{tag};'.format(r=radius, lat=lat, lon=lon, tag=selector)
        ]
    query = '[out:json][timeout:25];(' + ''.join(
        item.format(r=radius, lat=lat, lon=lon) for item in selectors
    ) + ');out center tags ' + str(max(1, min(int(limit), 100))) + ';'
    body = urllib.parse.urlencode({"data": query}).encode("utf-8")
    data = None
    last_error = None
    for endpoint in OVERPASS_URLS:
        fallback_req = urllib.request.Request(endpoint, data=body, headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json"
        }, method="POST")
        try:
            with urllib.request.urlopen(fallback_req, timeout=30) as response:
                data = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            last_error = "HTTP {}".format(exc.code)
        except (urllib.error.URLError, TimeoutError):
            last_error = "falha de conexão"
    if data is None:
        raise RuntimeError(
            "As fontes públicas de mapas estão temporariamente indisponíveis ({}). "
            "Aguarde alguns minutos antes de tentar novamente.".format(last_error or "sem resposta")
        )

    results = []
    seen = set()
    for item in data.get("elements", []):
        tags = item.get("tags") or {}
        name = str(tags.get("name") or "").strip()
        if not name:
            continue
        osm_id = "osm:{}:{}".format(item.get("type", "node"), item.get("id", ""))
        if osm_id in seen:
            continue
        seen.add(osm_id)
        center = item.get("center") or item
        address_parts = [
            tags.get("addr:street"), tags.get("addr:housenumber"),
            tags.get("addr:suburb"), tags.get("addr:city") or city,
            tags.get("addr:state") or state
        ]
        address = ", ".join(str(x) for x in address_parts if x)
        phone = tags.get("contact:phone") or tags.get("phone") or ""
        website = tags.get("contact:website") or tags.get("website") or ""
        results.append({
            "id": osm_id,
            "name": name[:180],
            "phone": phone[:80],
            "website": website[:300],
            "address": address[:300],
            "lat": center.get("lat"),
            "lon": center.get("lon"),
            "category": tags.get("shop") or tags.get("office") or tags.get("amenity") or tags.get("leisure") or category,
            "source_url": "https://www.openstreetmap.org/{}/{}".format(item.get("type", "node"), item.get("id", ""))
        })
        if len(results) >= max(1, min(int(limit), 100)):
            break
    return results
