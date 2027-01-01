from app import create_app

# Pages HTML : elles ne font pas partie de l'API
PAGES = {
    "/login", "/logout", "/change-password", "/users", "/dashboard", "/log-explorer",
    "/log-simulator", "/upload-files", "/search-history-page", "/alerts-page",
    "/analytics", "/metadata-explorer", "/machine-learning",
}


def test_every_api_route_is_documented():
    app = create_app()
    paths = app.test_client().get("/apispec_1.json").json["paths"]
    documented = {
        (path, method.upper()) for path, methods in paths.items() for method in methods
    }
    expected = {
        (rule.rule.replace("<", "{").replace(">", "}"), method)
        for rule in app.url_map.iter_rules()
        for method in rule.methods - {"HEAD", "OPTIONS"}
        if rule.rule not in PAGES
        and not rule.endpoint.startswith(("flasgger", "static"))
    }
    assert expected - documented == set()
