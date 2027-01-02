"""Adresses /api/v1/... : la version 1 de l'API, en plus des adresses d'origine."""
from werkzeug.exceptions import HTTPException, MethodNotAllowed

PREFIX = "/api/v1/"


class ApiVersion:
    """/api/v1/logs mene a /logs, et /api/v1/users a /api/users.

    Seules les routes documentees dans Swagger sont concernees, pas les pages.
    """

    def __init__(self, app):
        self.app, self.next = app, app.wsgi_app

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path.startswith(PREFIX):
            rest = "/" + path[len(PREFIX):]
            for target in ("/api" + rest, rest):
                if self.is_api(target, environ.get("REQUEST_METHOD", "GET")):
                    environ["PATH_INFO"] = target
                    break
        return self.next(environ, start_response)

    def is_api(self, path, method):
        try:
            endpoint, _ = self.app.url_map.bind("").match(path, method=method)
        except MethodNotAllowed:
            return True  # la route existe : elle repondra 405
        except HTTPException:
            return False
        return "---" in (self.app.view_functions[endpoint].__doc__ or "")
