from flask import Flask, jsonify, render_template, request
import yfinance as yf
import json
import os
from datetime import datetime

app = Flask(__name__)
BASE = os.path.dirname(os.path.abspath(__file__))

PORTFOLIO_FILE = os.path.join(BASE, "portfolio.json")
DECISIONS_FILE = os.path.join(BASE, "decisions.json")

COMPANY_NAMES = {
    "NVDA":  "NVIDIA",
    "MSFT":  "Microsoft",
    "AMZN":  "Amazon",
    "META":  "Meta Platforms",
    "BRK-B": "Berkshire Hathaway",
    "UNH":   "UnitedHealth",
}


def load_portfolio():
    with open(PORTFOLIO_FILE) as f:
        return json.load(f)


def save_portfolio(p):
    with open(PORTFOLIO_FILE, "w") as f:
        json.dump(p, f, indent=2)


def load_decisions():
    with open(DECISIONS_FILE) as f:
        return json.load(f)


def save_decisions(d):
    with open(DECISIONS_FILE, "w") as f:
        json.dump(d, f, indent=2)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/portfolio")
def get_portfolio():
    p = load_portfolio()
    positions = []
    for ticker, pos in p["positions"].items():
        shares = pos["shares"]
        avg_cost = pos["avg_cost"]
        current = pos["current_price"]
        cost_basis = shares * avg_cost
        market_value = shares * current
        pnl = market_value - cost_basis
        pnl_pct = (pnl / cost_basis * 100) if cost_basis else 0
        positions.append({
            "ticker": ticker,
            "name": COMPANY_NAMES.get(ticker, ticker),
            "shares": shares,
            "avg_cost": round(avg_cost, 2),
            "current_price": round(current, 2),
            "cost_basis": round(cost_basis, 2),
            "market_value": round(market_value, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "last_updated": pos["last_updated"],
        })

    total_market_value = sum(pos["market_value"] for pos in positions) + p["cash"]
    total_cost = sum(pos["cost_basis"] for pos in positions)
    total_unrealized_pnl = sum(pos["pnl"] for pos in positions)
    total_pnl = total_unrealized_pnl + p["realized_pnl"]
    total_return_pct = (total_pnl / p["starting_capital"] * 100) if p["starting_capital"] else 0

    return jsonify({
        "starting_capital": p["starting_capital"],
        "cash": round(p["cash"], 2),
        "total_value": round(total_market_value, 2),
        "total_cost": round(total_cost, 2),
        "unrealized_pnl": round(total_unrealized_pnl, 2),
        "realized_pnl": round(p["realized_pnl"], 2),
        "total_pnl": round(total_pnl, 2),
        "total_return_pct": round(total_return_pct, 2),
        "positions": sorted(positions, key=lambda x: x["market_value"], reverse=True),
    })


@app.route("/api/decisions")
def get_decisions():
    return jsonify(list(reversed(load_decisions())))


@app.route("/api/refresh", methods=["POST"])
def refresh_prices():
    p = load_portfolio()
    today = datetime.now().strftime("%Y-%m-%d")
    updated = []
    errors = []
    for ticker in list(p["positions"].keys()):
        try:
            tk = yf.Ticker(ticker)
            price = round(tk.fast_info.last_price, 2)
            p["positions"][ticker]["current_price"] = price
            p["positions"][ticker]["last_updated"] = today
            updated.append({"ticker": ticker, "price": price})
        except Exception as e:
            errors.append({"ticker": ticker, "error": str(e)})
    save_portfolio(p)
    return jsonify({"updated": updated, "errors": errors, "as_of": today})


@app.route("/api/decision", methods=["POST"])
def add_decision():
    """Add a new buy/sell decision (called by Claude)."""
    data = request.json
    p = load_portfolio()
    d = load_decisions()

    ticker = data["ticker"].upper()
    action = data["action"].upper()
    shares = int(data["shares"])
    rationale = data["rationale"]
    today = datetime.now().strftime("%Y-%m-%d")

    # Fetch live price
    try:
        tk = yf.Ticker(ticker)
        price = round(tk.fast_info.last_price, 2)
    except Exception as e:
        return jsonify({"error": f"Price fetch failed: {e}"}), 400

    total = round(price * shares, 2)

    if action == "BUY":
        if p["cash"] < total:
            return jsonify({"error": f"Insufficient cash. Have ${p['cash']:.2f}, need ${total:.2f}"}), 400
        p["cash"] = round(p["cash"] - total, 2)
        if ticker in p["positions"]:
            pos = p["positions"][ticker]
            new_shares = pos["shares"] + shares
            new_avg = round((pos["avg_cost"] * pos["shares"] + price * shares) / new_shares, 4)
            pos["shares"] = new_shares
            pos["avg_cost"] = new_avg
            pos["current_price"] = price
            pos["last_updated"] = today
        else:
            p["positions"][ticker] = {
                "shares": shares,
                "avg_cost": price,
                "current_price": price,
                "last_updated": today,
            }
            COMPANY_NAMES.setdefault(ticker, ticker)

    elif action == "SELL":
        if ticker not in p["positions"] or p["positions"][ticker]["shares"] < shares:
            return jsonify({"error": "Not enough shares to sell"}), 400
        pos = p["positions"][ticker]
        realized = round((price - pos["avg_cost"]) * shares, 2)
        p["realized_pnl"] = round(p["realized_pnl"] + realized, 2)
        p["cash"] = round(p["cash"] + total, 2)
        pos["shares"] -= shares
        pos["current_price"] = price
        pos["last_updated"] = today
        if pos["shares"] == 0:
            closed = {**pos, "ticker": ticker, "close_price": price, "close_date": today, "realized_pnl": realized}
            p["closed_positions"].append(closed)
            del p["positions"][ticker]

    new_id = max((x["id"] for x in d), default=0) + 1
    d.append({
        "id": new_id,
        "date": today,
        "action": action,
        "ticker": ticker,
        "shares": shares,
        "price": price,
        "total": total,
        "rationale": rationale,
    })

    save_portfolio(p)
    save_decisions(d)
    return jsonify({"status": "ok", "id": new_id, "price": price, "total": total})


if __name__ == "__main__":
    app.run(debug=True, port=5001)
