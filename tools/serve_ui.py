#!/usr/bin/env python3
"""Simple static server with correct MIME types for modern frontends.

Usage: python3 tools/serve_ui.py --dir app/ui --port 8000
"""
import argparse
from http.server import SimpleHTTPRequestHandler, HTTPServer
import mimetypes
import os


def make_handler(directory: str):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=directory, **kwargs)
        def end_headers(self):
            # Allow cross-origin requests for assets like GLB
            self.send_header('Access-Control-Allow-Origin', '*')
            super().end_headers()

    # Ensure .mjs and typical frontend extensions map to correct MIME types
    mimetypes.add_type('application/javascript', '.mjs')
    mimetypes.add_type('application/javascript', '.js')
    mimetypes.add_type('text/css', '.css')
    mimetypes.add_type('application/wasm', '.wasm')

    # Update handler's extension map for Python versions that don't set these
    Handler.extensions_map.update({
        '.js': 'application/javascript',
        '.mjs': 'application/javascript',
        '.wasm': 'application/wasm',
        '': 'application/octet-stream',
    })

    return Handler


def run(directory: str, port: int):
    handler = make_handler(directory)
    server = HTTPServer(('0.0.0.0', port), handler)
    print(f"Serving {os.path.abspath(directory)} at http://0.0.0.0:{port}")
    try:
        # wrap to add simple CORS support for cross-origin GLB loading
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nShutting down')
        server.server_close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dir', default='app/ui', help='Directory to serve')
    parser.add_argument('--port', type=int, default=8000, help='Port to listen on')
    args = parser.parse_args()
    run(args.dir, args.port)


if __name__ == '__main__':
    main()
