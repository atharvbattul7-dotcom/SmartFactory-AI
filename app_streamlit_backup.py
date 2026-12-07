
from flask import Flask, render_template, jsonify

app = Flask(__name__)

# Demonstration factory data
factory_data = {
    "production": 3840,
    "target": 4200,
    "machines": 12,
    "running": 9,
    "defects": 86,
    "energy": 3280,
    "efficiency": 91.5
}

machines = [
    {"name": "CNC Machine 01", "status": "Running", "efficiency": 96},
    {"name": "Assembly Unit 02", "status": "Running", "efficiency": 92},
    {"name": "Packaging Unit 03", "status": "Maintenance", "efficiency": 65},
    {"name": "Welding Machine 04", "status": "Running", "efficiency": 89},
    {"name": "Cutting Machine 05", "status": "Stopped", "efficiency": 40}
]

@app.route("/")
def dashboard():
    return render_template(
        "index.html",
        data=factory_data,
        machines=machines
    )

@app.route("/api/data")
def api_data():
    return jsonify({
        "factory": factory_data,
        "machines": machines
    })

if __name__ == "__main__":
    app.run(debug=True)
