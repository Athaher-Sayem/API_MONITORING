from flask import Blueprint, Flask

app = Flask(__name__)
bp = Blueprint("api", __name__, url_prefix="/api")


@bp.route("/books", methods=["GET", "POST"])
def books():
    return []


@bp.get("/books/<int:id>")
def book(id):
    return {}


app.register_blueprint(bp, url_prefix="/v1")
