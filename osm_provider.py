"""Consulta pública ao OpenStreetMap via Nominatim e Overpass.
Respeita limites conservadores, importa somente dados de estabelecimentos e
nunca presume consentimento para contato ou compartilhamento.
"""
import json
import re
import urllib.parse
import urllib.request
import urllib.error

USER_AGENT = "VertikaLeadHunter/1.0 (OpenStreetMap public-data integration)"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"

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
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError("OpenStreetMap respondeu HTTP {}. Tente novamente mais tarde.".format(exc.code)) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError("Não foi possível conectar ao OpenStreetMap agora. Tente novamente mais tarde.") from exc

def _geocode(city, state):
    query = ", ".join(x for x in (city, state, "Brasil") if x)
    url = NOMINATIM_URL + "?" + urllib.parse.urlencode({
        "q": query, "format": "jsonv2", "limit": 1, "countrycodes": "br"
    })
    rows = _get_json(url, timeout=20)
    if not rows:
        raise RuntimeError("Não encontrei essa cidade/região no OpenStreetMap. Confira o nome e a UF.")
    row = rows[0]
    return float(row["lat"]), float(row["lon"])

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
            'node(around:{r},{lat},{lon})[name]{tag};'.format(tag=selector),
            'way(around:{r},{lat},{lon})[name]{tag};'.format(tag=selector)
        ]
    query = '[out:json][timeout:25];(' + ''.join(
        item.format(r=radius, lat=lat, lon=lon) for item in selectors
    ) + ');out center tags ' + str(max(1, min(int(limit), 100))) + ';'
    body = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(OVERPASS_URL, data=body, headers={
        "User-Agent": USER_AGENT,
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json"
    }, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=40) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("O servidor público de mapas está limitando consultas no momento. Aguarde um pouco e tente novamente.") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError("Não foi possível consultar a base pública de mapas agora.") from exc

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
