from flask import Flask, request, jsonify
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta
from prometheus_client import Counter, generate_latest, CONTENT_TYPE_LATEST

app = Flask(__name__)

# SQLite database config
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///tailor.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)


# ------------ MODELS ------------

class Fabric(db.Model):
    __tablename__ = "fabric"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    fabric_type = db.Column(db.String(100), nullable=False)
    color = db.Column(db.String(50), nullable=False)
    gsm = db.Column(db.Integer, nullable=False)
    stock_meters = db.Column(db.Float, nullable=False, default=0.0)


class Order(db.Model):
    __tablename__ = "orders"

    id = db.Column(db.Integer, primary_key=True)
    customer_name = db.Column(db.String(100), nullable=False)
    fabric_id = db.Column(db.Integer, db.ForeignKey("fabric.id"), nullable=False)
    quantity_meters = db.Column(db.Float, nullable=False)
    order_date = db.Column(db.Date, nullable=False)

    fabric = db.relationship("Fabric", backref="orders")


# ------------ METRICS ------------

orders_created = Counter(
    "orders_created_total",
    "Total number of orders created"
)

prediction_requests = Counter(
    "prediction_requests_total",
    "Total number of prediction requests"
)


# ------------ HELPER: DEMAND PREDICTION ------------

def predict_next_week_demand(fabric_id: int) -> float:
    today = datetime.utcnow().date()
    days_ago_28 = today - timedelta(days=28)

    orders = (
        Order.query
        .filter(Order.fabric_id == fabric_id)
        .filter(Order.order_date >= days_ago_28)
        .all()
    )

    if not orders:
        return 0.0

    usage_per_week = {}
    for o in orders:
        week_num = o.order_date.isocalendar()[1]
        usage_per_week.setdefault(week_num, 0.0)
        usage_per_week[week_num] += o.quantity_meters

    last_weeks_usage = list(usage_per_week.values())
    if not last_weeks_usage:
        return 0.0

    avg_usage = sum(last_weeks_usage) / len(last_weeks_usage)
    return avg_usage


# ------------ ROUTES ------------

@app.route("/")
def home():
    return "Smart Tailor Inventory & Demand Prediction – DevOps Project"


@app.route("/fabrics", methods=["POST"])
def add_fabric():
    data = request.get_json()

    fabric = Fabric(
        name=data["name"],
        fabric_type=data["fabric_type"],
        color=data["color"],
        gsm=data["gsm"],
        stock_meters=data["stock_meters"],
    )

    db.session.add(fabric)
    db.session.commit()

    return jsonify({"message": "Fabric added", "id": fabric.id}), 201


@app.route("/fabrics", methods=["GET"])
def list_fabrics():
    fabrics = Fabric.query.all()
    result = []
    for f in fabrics:
        result.append({
            "id": f.id,
            "name": f.name,
            "fabric_type": f.fabric_type,
            "color": f.color,
            "gsm": f.gsm,
            "stock_meters": f.stock_meters,
        })
    return jsonify(result)


@app.route("/orders", methods=["POST"])
def add_order():
    data = request.get_json()

    fabric = Fabric.query.get(data["fabric_id"])
    if not fabric:
        return jsonify({"error": "Fabric not found"}), 404

    if fabric.stock_meters < data["quantity_meters"]:
        return jsonify({"error": "Not enough stock"}), 400

    order = Order(
        customer_name=data["customer_name"],
        fabric_id=data["fabric_id"],
        quantity_meters=data["quantity_meters"],
        order_date=datetime.utcnow().date()
    )

    fabric.stock_meters -= data["quantity_meters"]

    db.session.add(order)
    db.session.commit()

    orders_created.inc()

    return jsonify({"message": "Order created", "id": order.id}), 201


@app.route("/orders", methods=["GET"])
def list_orders():
    orders = Order.query.all()
    result = []
    for o in orders:
        result.append({
            "id": o.id,
            "customer_name": o.customer_name,
            "fabric_id": o.fabric_id,
            "quantity_meters": o.quantity_meters,
            "order_date": o.order_date.isoformat(),
        })
    return jsonify(result)


@app.route("/predict/<int:fabric_id>", methods=["GET"])
def predict_demand(fabric_id):
    fabric = Fabric.query.get(fabric_id)
    if not fabric:
        return jsonify({"error": "Fabric not found"}), 404

    prediction_requests.inc()

    predicted = predict_next_week_demand(fabric_id)
    suggested_to_order = max(0.0, predicted - fabric.stock_meters)

    return jsonify({
        "fabric_id": fabric_id,
        "fabric_name": fabric.name,
        "predicted_next_week_meters": predicted,
        "current_stock_meters": fabric.stock_meters,
        "suggested_to_order_meters": suggested_to_order
    })


@app.route("/metrics")
def metrics():
    data = generate_latest()
    return data, 200, {"Content-Type": CONTENT_TYPE_LATEST}


if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(host="0.0.0.0", port=5000, debug=True)
