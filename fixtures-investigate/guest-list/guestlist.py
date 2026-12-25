from flask import Flask, jsonify

GUESTS = ["Ada", "Grace", "Linus"]

app = Flask(__name__)


@app.get("/guests")
def guests():
    return jsonify(sorted(GUESTS))
