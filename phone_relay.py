"""Bridge the dashboard (not VibeSkua) from Fedora to one phone on Wi-Fi."""

import argparse
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address

ROUTES = {'/': 'text/html', '/api/snapshot': 'application/json'}
LIMIT = 4 * 1024 * 1024


def relay_handler(upstream, allowed, authority):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.client_address[0] not in allowed or self.headers.get('Host') != authority:
                self.send_error(403)
                return
            content_type = ROUTES.get(self.path)
            if content_type is None:
                self.send_error(404)
                return
            conn = HTTPConnection(*upstream, timeout=4)
            try:
                conn.request('GET', self.path)
                upstream_response = conn.getresponse()
                if upstream_response.status != 200 or upstream_response.headers.get_content_type() != content_type:
                    raise ValueError('Unexpected upstream response')
                payload = upstream_response.read(LIMIT + 1)
                if len(payload) > LIMIT:
                    raise ValueError('Response too large')
                if self.path == '/api/snapshot' and b'"sample_age_seconds":' not in payload:
                    raise ValueError('Not an Army Monitor snapshot')
                if self.path == '/' and b'id="workers"' not in payload:
                    raise ValueError('Not an Army Monitor page')
            except (OSError, HTTPException, ValueError):
                self.send_error(502, 'Army Monitor is not responding on the VM')
                return
            finally:
                conn.close()
            self.send_response(200)
            self.send_header('Content-Type', content_type + '; charset=utf-8')
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.end_headers()
            self.wfile.write(payload)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bind', type=IPv4Address, required=True, help='Fedora Wi-Fi IPv4 address')
    parser.add_argument('--phone', type=IPv4Address, required=True, help='Phone Wi-Fi IPv4 address')
    parser.add_argument('--vm', type=IPv4Address, required=True, help='Private IPv4 address of the Windows VM')
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    if args.bind.is_unspecified or args.phone.is_unspecified or not 1024 <= args.port <= 65535:
        parser.error('Use specific addresses and an unprivileged port')
    bind, phone = str(args.bind), str(args.phone)
    authority = f'{bind}:{args.port}'
    handler = relay_handler((str(args.vm), 8088), {bind, phone}, authority)
    with ThreadingHTTPServer((bind, args.port), handler) as server:
        print(f'On your phone, open http://{authority}/ (allowed phone: {phone}). Ctrl+C stops the relay.', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
