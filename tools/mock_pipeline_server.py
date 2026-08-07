#!/usr/bin/env python3
"""Lightweight mock pipeline server with SSE for frontend development.

Endpoints:
- POST /api/generate -> { execution_id }
- GET  /api/pipeline/<id>/stream -> text/event-stream SSE
- GET  /api/pipeline/<id>/status -> final status
- GET  /api/pipeline/output/<id>/<filename> -> placeholder file

This server simulates backend stages and emits events tied to real backend
state so the UI can react to actual events.
"""
import json
import queue
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import urlparse, parse_qs

HOST = '0.0.0.0'
PORT = 8769

# Execution state stores
EXEC_QUEUES: dict[str, queue.Queue] = {}
EXEC_STATUS: dict[str, dict] = {}


def emit_event(execution_id: str, event: dict):
    q = EXEC_QUEUES.get(execution_id)
    if q:
        q.put(event)


def run_simulation(execution_id: str, prompt: str):
    stages = [
        'planner', 'research', 'script', 'asset_collection',
        'voiceover', 'video_generation', 'subtitles', 'upload', 'notification',
    ]

    # small initial log
    emit_event(execution_id, {
        'event_type': 'log.line', 'message': f'Starting pipeline for: {prompt}', 'timestamp': time.time(), 'severity': 'info', 'stage': None, 'payload': {}
    })

    for stage in stages:
        emit_event(execution_id, {
            'event_type': 'stage.started', 'stage': stage, 'message': f'{stage} started', 'timestamp': time.time(), 'severity': 'info', 'payload': {'status': 'running'}
        })
        # simulate variable work with smaller granularity and progress logs
        for i in range(3):
            time.sleep(0.8)
            emit_event(execution_id, {
                'event_type': 'log.line', 'stage': stage, 'message': f'{stage} progress {(i+1)*33}%', 'timestamp': time.time(), 'severity': 'info', 'payload': {}
            })
        # random small hiccup simulation
        time.sleep(0.6)
        emit_event(execution_id, {
            'event_type': 'stage.completed', 'stage': stage, 'message': f'{stage} completed', 'timestamp': time.time(), 'severity': 'info', 'payload': {'duration_ms': 1200}
        })

    # final pipeline completed
    time.sleep(0.6)
    EXEC_STATUS[execution_id]['status'] = 'completed'
    EXEC_STATUS[execution_id]['output_path'] = 'output/final_reel.mp4'
    emit_event(execution_id, {
        'event_type': 'pipeline.completed', 'message': json.dumps({'output_path': EXEC_STATUS[execution_id]['output_path']}), 'timestamp': time.time(), 'severity': 'info', 'payload': {'output_path': EXEC_STATUS[execution_id]['output_path']}
    })


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def _send_json(self, obj, code=200):
        data = json.dumps(obj).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == '/api/generate':
            length = int(self.headers.get('Content-Length') or 0)
            body = self.rfile.read(length).decode('utf-8') if length > 0 else '{}'
            try:
                payload = json.loads(body)
            except Exception:
                payload = {}
            prompt = payload.get('prompt', 'Untitled')
            exec_id = str(uuid.uuid4())
            q = queue.Queue()
            EXEC_QUEUES[exec_id] = q
            EXEC_STATUS[exec_id] = {'status': 'running', 'output_path': None}

            # start background simulation
            t = threading.Thread(target=run_simulation, args=(exec_id, prompt), daemon=True)
            t.start()

            self._send_json({'execution_id': exec_id}, code=HTTPStatus.OK)
            return

        self.send_response(404)
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        # serve a companion GLB if requested (load from user's Downloads or repo)
        if path == '/models/companion.glb':
            # try local repo asset first
            candidates = [
                '/home/naga-santhosh/ytbot/app/ui/src/assets/companion.glb',
                '/home/naga-santhosh/Downloads/8ca15bd13d41427fb581c3c2a3a1d1b5.glb',
            ]
            for p in candidates:
                try:
                    with open(p, 'rb') as f:
                        data = f.read()
                    self.send_response(200)
                    self.send_header('Content-Type', 'model/gltf-binary')
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(data)
                    return
                except FileNotFoundError:
                    continue
            self.send_response(404)
            self.end_headers()
            return

        # SSE stream
        if path.startswith('/api/pipeline/') and path.endswith('/stream'):
            exec_id = path.split('/')[3]
            q = EXEC_QUEUES.get(exec_id)
            if q is None:
                self.send_response(404)
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                return

            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('Connection', 'keep-alive')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()

            # stream events until pipeline completes
            while True:
                try:
                    event = q.get(timeout=30)
                    # SSE: send data: <json>\n\n
                    data = json.dumps(event)
                    payload = f'data: {data}\n\n'.encode('utf-8')
                    try:
                        self.wfile.write(payload)
                        self.wfile.flush()
                    except BrokenPipeError:
                        break
                    # break after pipeline completed event
                    if event.get('event_type') in ('pipeline.completed', 'pipeline.failed'):
                        break
                except queue.Empty:
                    # keep connection alive
                    try:
                        self.wfile.write(b': keepalive\n\n')
                        self.wfile.flush()
                    except BrokenPipeError:
                        break
            return

        # status
        if path.startswith('/api/pipeline/') and path.endswith('/status'):
            exec_id = path.split('/')[3]
            status = EXEC_STATUS.get(exec_id)
            if status is None:
                self.send_response(404)
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                return
            self._send_json({'execution_id': exec_id, 'status': status['status'], 'output_path': status.get('output_path'), 'error': None})
            return

        # serve output placeholder
        if path.startswith('/api/pipeline/output/') or path.startswith('/api/pipeline/output'):
            # respond with 204 or simple text placeholder
            self.send_response(204)
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            return

        self.send_response(404)
        self.end_headers()


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def run():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Mock pipeline server listening on http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nShutting down')
        server.server_close()


if __name__ == '__main__':
    run()
