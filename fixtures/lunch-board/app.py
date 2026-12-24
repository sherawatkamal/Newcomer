import json
import os
from pathlib import Path

from flask import Flask, render_template_string

CURRENCY = os.environ["MENU_CURRENCY"]
MENU = json.loads(Path(__file__).with_name("menu.json").read_text())

PAGE = """<!doctype html>
<title>Lunch</title>
<h1>Today's lunch</h1>
<ul>
{% for dish in menu %}
  <li>{{ dish.name }}: {{ "%.2f"|format(dish.price) }} {{ currency }}</li>
{% endfor %}
</ul>
"""

app = Flask(__name__)


@app.get("/")
def index():
    return render_template_string(PAGE, menu=MENU, currency=CURRENCY)


if __name__ == "__main__":
    app.run(port=5000)
