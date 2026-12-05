import http.server, threading, json, sys
result = {}
done = threading.Event()
class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get('content-length', 0)); result['body'] = self.rfile.read(n).decode()
        done.set(); self.send_response(204); self.end_headers()
    def do_GET(self):
        if self.path.startswith('/wait'):
            done.wait(240); self.send_response(200); self.send_header('content-type','image/gif'); self.end_headers(); return
        return super().do_GET()
http.server.ThreadingHTTPServer(('127.0.0.1', 18788), H).serve_forever()
