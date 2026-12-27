"""Offline browser demo. Never send sample data to a server."""

from urllib.parse import urlsplit


def serve(route):
    u = urlsplit(route.request.url)
    if "/hotel/" in u.path:
        route.fulfill(
            content_type="text/html",
            body='<div class="hp-gallery-grid"><img width=250 height=250 src="https://cf.bstatic.com/images/hotel/demo.jpg"></div>',
        )
        return
    if "/searchresults" not in u.path:
        route.abort()
        return
    cards = "".join(
        f"""<article data-testid="property-card"><a href="/hotel/sample/{i}">
        <h3 data-testid="title">Demo inn {i}</h3></a>Queen studio<br>1 double bed
        <p data-testid="price-and-discounted-price">AUD {300 + i * 50}</p></article>"""
        for i in range(1, 6)
    )
    route.fulfill(content_type="text/html", body=cards)


def demo(x):
    for p in x["photos"]:
        p.update(result="Unclear", evidence="Simulation only", model="demo")
    x["status"] = "Simulated"


class DemoPages:
    """Intercept only demo requests, leaving the dashboard and signed-in tabs alone."""

    def __init__(self, context):
        self.context = context

    def new_page(self):
        page = self.context.new_page()
        page.route("**/*", serve)
        return page
