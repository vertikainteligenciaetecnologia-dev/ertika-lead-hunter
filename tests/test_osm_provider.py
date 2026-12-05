import io
import json
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

import osm_provider


class OSMFailoverTests(unittest.TestCase):
    def test_geocoder_falls_back_to_photon_when_nominatim_is_limited(self):
        photon_result = {
            "features": [{
                "geometry": {"coordinates": [-46.6333, -23.5505]}
            }]
        }
        with patch.object(
            osm_provider, "_get_json",
            side_effect=[RuntimeError("OpenStreetMap respondeu HTTP 629."), photon_result]
        ) as get_json:
            lat, lon = osm_provider._geocode("São Paulo", "SP")
        self.assertAlmostEqual(lat, -23.5505)
        self.assertAlmostEqual(lon, -46.6333)
        self.assertEqual(get_json.call_count, 2)
        self.assertIn("photon.komoot.io", get_json.call_args_list[1].args[0])

    def test_overpass_uses_second_instance_after_http_error(self):
        payload = {"elements": [{
            "type": "node", "id": 123,
            "lat": -23.55, "lon": -46.63,
            "tags": {"name": "Empresa Teste", "shop": "beauty"}
        }]}
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(payload).encode("utf-8")
        first_error = urllib.error.HTTPError(
            osm_provider.OVERPASS_URLS[0], 429, "Too Many Requests", {}, io.BytesIO(b"")
        )
        with patch.object(osm_provider, "_geocode", return_value=(-23.55, -46.63)):
            with patch.object(osm_provider.urllib.request, "urlopen", side_effect=[first_error, response]) as urlopen:
                rows = osm_provider.search_osm("salão de beleza", "São Paulo", "SP", 10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Empresa Teste")
        self.assertEqual(urlopen.call_count, 2)
        self.assertIn(osm_provider.OVERPASS_URLS[1], urlopen.call_args_list[1].args[0].full_url)
        self.assertIn(b"around%3A12000%2C-23.55%2C-46.63", urlopen.call_args_list[1].args[0].data)


if __name__ == "__main__":
    unittest.main()
