"""Точка входа: запуск локального сервера разработки.

Запуск:
    python app.py            # http://127.0.0.1:5000
    FLASK_DEBUG=1 python app.py
"""

import os

from import_quality import create_app

app = create_app()

if __name__ == "__main__":
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=debug)
