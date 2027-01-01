import redis
from flask import Flask
from flask_session import Session
from flasgger import Swagger
from pymongo import MongoClient
from .routes.files import bp as files_bp
from .config import Config
from .routes.search import bp as search_bp
from .routes.alerts import bp as alerts_bp
from .routes.stats import bp as stats_bp
from .services import auth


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
    from .routes.auth import bp as auth_bp
    from .routes.users import bp as users_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(users_bp)
    from .routes.dashboards import bp as dashboards_bp
    app.register_blueprint(dashboards_bp)
    from .routes.anomalies import bp as anomalies_bp
    app.register_blueprint(anomalies_bp)
    from .routes.predictions import bp as predictions_bp
    app.register_blueprint(predictions_bp)
    from .routes.machine_learning import bp as machine_learning_bp
    app.register_blueprint(machine_learning_bp)

    # Sessions dans Redis, puis controle d'acces avant chaque requete
    app.config["SESSION_REDIS"] = redis.Redis(
        host=app.config["REDIS_HOST"], port=app.config["REDIS_PORT"]
    )
    Session(app)
    auth.login_manager.init_app(app)
    app.before_request(lambda: auth.access_error())
    return app
