import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, Request

from app import request_log_reset, reset_origin


def request(client, origin='http://192.168.56.246:8088', host='192.168.56.246:8088', confirmation='confirmed'):
    headers = [(b'host', host.encode()), (b'origin', origin.encode())]
    if confirmation:
        headers.append((b'x-army-reset', confirmation.encode()))
    return Request({'type':'http','method':'POST','headers':headers,'client':(client,4000),'server':('192.168.56.246',8088)})


class ResetRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_reset_only_writes_marker_for_authorized_same_origin_request(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'VIBESKUA_RESET_FROM':'192.168.56.1'}):
            target = Path(directory) / '.reset-logs'
            with patch('app.RESET_REQUEST', target):
                for req in (request('192.168.56.8'), request('192.168.56.1', origin='http://other.example'),
                            request('192.168.56.1', host='other.example'), request('192.168.56.1', confirmation=None)):
                    with self.assertRaises(HTTPException) as error:
                        await request_log_reset(req)
                    self.assertEqual(error.exception.status_code, 403)
                    self.assertFalse(target.exists())
                self.assertEqual(await request_log_reset(request('192.168.56.1')), {'reset_requested':True})
                self.assertTrue(target.exists())

    def test_same_machine_is_allowed_without_configured_relay(self):
        with patch.dict('os.environ', {'VIBESKUA_RESET_FROM':''}):
            self.assertIsNotNone(reset_origin(request('192.168.56.246')))
            self.assertIsNone(reset_origin(request('192.168.56.1')))
