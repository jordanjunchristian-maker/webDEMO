"""Start the ExamGuard website and open it in the default browser."""

import webbrowser
from http.server import ThreadingHTTPServer

from database import check_database
from login import ExamGuardRequestHandler, HOST, PORT


def main() -> None:
    check_database()
    with ThreadingHTTPServer((HOST, PORT), ExamGuardRequestHandler) as server:
        if HOST in ("0.0.0.0", "::"):
            print(f"ExamGuard is listening on {HOST}:{PORT}.")
        else:
            url = f"http://{HOST}:{PORT}"
            if not webbrowser.open(url):
                raise RuntimeError(f"Could not open the ExamGuard website at {url}.")
            print(f"ExamGuard is running at {url}. Press Ctrl+C to stop.")
        server.serve_forever()


if __name__ == "__main__":
    main()
