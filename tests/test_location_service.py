import json
from pathlib import Path
import unittest

from app.services.location_service import PUBLIC_SETTLEMENTS, public_location, public_post


class LocationTests(unittest.TestCase):
    def test_full_addresses_only_expose_known_settlements(self):
        cases = json.loads(Path(__file__).with_name('location_cases.json').read_text(encoding='utf-8'))
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(public_location(value), expected)

    def test_all_settlements_hide_numbers_and_buildings(self):
        for town, names in PUBLIC_SETTLEMENTS.items():
            for name in names:
                with self.subTest(town=town, name=name):
                    self.assertEqual(public_location(f'{town}字{name}１２３番地 建物名１０１号'), f'{town} {name}')

    def test_projection_keeps_original_private_address(self):
        original = {'location': '和泊町国頭123番地', 'owner_name': '所有者'}
        projected = public_post(original)
        self.assertEqual(projected['location'], '和泊町')
        self.assertEqual(original['location'], '和泊町国頭123番地')
        self.assertNotIn('owner_name', projected)
