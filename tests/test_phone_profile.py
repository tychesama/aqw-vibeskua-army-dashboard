import unittest

from fastapi import Request

from app import phone_request_allowed
from laptop_phone import choose_wifi, private_ipv4


class PhoneProfileTests(unittest.TestCase):
    def wifi(self, address, mask='255.255.255.0', private=True):
        return {'address':address, 'mask':mask, 'private':private}

    def test_selects_phone_subnet_not_other_wifi(self):
        interfaces = [self.wifi('192.168.1.4'),self.wifi('192.168.68.12'),self.wifi('169.254.1.9')]
        self.assertEqual(choose_wifi('192.168.68.99', interfaces),'192.168.68.12')

    def test_rejects_public_wrong_network_and_ambiguous(self):
        for phone, interfaces in (
            ('8.8.8.8',[self.wifi('192.168.68.12')]),
            ('192.168.68.99',[self.wifi('192.168.68.12',private=False)]),
            ('192.168.86.99',[self.wifi('192.168.68.12')]),
            ('192.168.68.12',[self.wifi('192.168.68.12')]),
            ('192.168.68.255',[self.wifi('192.168.68.12')]),
            ('192.168.68.99',[self.wifi('192.168.68.12'), self.wifi('192.168.68.13')]),
        ):
            with self.subTest(phone=phone, interfaces=interfaces), self.assertRaises(ValueError):
                choose_wifi(phone,interfaces)
        with self.assertRaises(ValueError):
            private_ipv4('127.0.0.1')

    def test_direct_phone_only(self):
        def allowed(client, host):
            req = Request({'type':'http','headers':[(b'host',host.encode())],
                           'client':(client,50000),'server':('192.168.68.12',8765)})
            return phone_request_allowed(req,'192.168.68.99')
        self.assertTrue(allowed('192.168.68.99','192.168.68.12:8765'))
        self.assertFalse(allowed('192.168.68.98','192.168.68.12:8765'))
        self.assertFalse(allowed('192.168.68.99','example.test'))
