from flask import Flask
from flasgger import Swagger
from pymongo import MongoClient
from .routes.files import bp as files_bp
from .config import Config
from .routes.search import bp as search_bp
from .routes.alerts import bp as alerts_bp
from .routes.stats import bp as stats_bp
def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # MongoDB connection
    mongo_client = MongoClient(
        app.config["MONGO_URI"],
        serverSelectionTimeoutMS=5000,
    )

    app.extensions["mongo_client"] = mongo_client
    app.extensions["mongo_db"] = mongo_client[app.config["MONGO_DB"]]

    # Swagger configuration
    app.config["SWAGGER"] = {
        "title": "Ecommerce Observability Platform API",
        "uiversion": 3,
    }

    Swagger(app)

    # Register API routes
    from .routes.main import bp as main_bp
    from .routes.upload import bp as upload_bp
    app.register_blueprint(files_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(upload_bp)
    app.register_blueprint(search_bp)
    app.register_blueprint(stats_bp)
    app.register_blueprint(alerts_bp)
    from .routes.metadata import bp as metadata_bp
    app.register_blueprint(metadata_bp)
    from .routes.analytics import bp as analytics_bp
    app.register_blueprint(analytics_bp)
    return app
