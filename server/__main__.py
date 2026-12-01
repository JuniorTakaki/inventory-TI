"""Sobe a API em modo desenvolvimento: python -m server"""
from server.app import create_app
from server.config import load_settings


def main() -> None:
    settings = load_settings()
    app = create_app(settings)
    app.run(host=settings.host, port=settings.port, debug=settings.debug)


if __name__ == "__main__":
    main()
