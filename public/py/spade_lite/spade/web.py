"""The web interface of an agent (agent.web), without a web server.

In the browser there is no HTTP server: the routes are kept, so a program can add them as in
SPADE and call its controllers directly, which is also how you test them.
"""


class WebApp:
    def __init__(self, agent):
        self.agent = agent
        self.routes = {}  # (method, path) -> (controller, template)
        self.static = {}
        self.menu = []
        self.template_paths = []
        self.port = None

    def add_get(self, path, controller, template, raw=False):
        self.routes[("GET", path)] = (controller, template)

    def add_post(self, path, controller, template, raw=False):
        self.routes[("POST", path)] = (controller, template)

    def add_static(self, prefix, path):
        prefix = prefix.rstrip("/")
        if not prefix:
            raise ValueError('Serve the files under a path, e.g. "/static"')
        if prefix == "/spade" or prefix.startswith("/spade/"):
            raise ValueError("/spade is the path of the pages of the agent")
        self.static[prefix] = str(path)

    def add_menu_entry(self, name, url, icon="fa fa-circle"):
        self.menu.append((name, url, icon))

    def add_template_path(self, path):
        self.template_paths.append(str(path))

    def start(self, hostname="localhost", port=10000, templates_path=None, token=None, **kwargs):
        self.port = port
        if templates_path:
            self.add_template_path(templates_path)
