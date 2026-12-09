"""The demo adapter's own routes, mounted at /api/ext/demo/x/. Only the web app imports this
module, so it may use Flask. Jobarr checks the extension key before these run: do not check it
again. `core` is `jobarr.plugin_api`, the only Jobarr names an adapter may use."""

from flask import Blueprint, jsonify, request


def blueprint(core):
    bp = Blueprint("demo_web", __name__)

    @bp.get("/hello")
    def hello():
        """A cheap call the extension can use to see that this adapter, not only Jobarr, is up."""
        return jsonify({"ok": True, "key": "demo", "settings": sorted(core.settings("demo"))})

    @bp.post("/remember")
    def remember():
        """The user typed their own answer to a form question in the page: keep it in Memory,
        so later runs can reuse it. Only the user's own words go here, never a guess."""
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        question, answer = body.get("question"), body.get("answer")
        if not isinstance(question, str) or not question.strip() \
                or not isinstance(answer, str) or not answer.strip():
            return jsonify({"ok": False, "error": "Send a question and an answer."}), 400
        result = core.remember_answer(core.config(), question, answer, source="answer:demo")
        return jsonify({"ok": True, "result": result})

    return bp
