from flask import Flask
from flasgger import Swagger

from .config import Config


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    app.config["SWAGGER"] = {
        "title": "Ecommerce Observability Platform API",
        "uiversion": 3,
    }

    Swagger(app)

    from .routes.main import bp as main_bp
    from .routes.upload import bp as upload_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(upload_bp)

    return app
