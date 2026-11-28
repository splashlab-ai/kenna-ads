"""One non-secret intake question, with a local dialog when available."""
import subprocess
import sys


def validate_question(spec):
    if not isinstance(spec, dict) or set(spec) - {"prompt", "choices"}:
        raise ValueError("Supply a prompt and optional choices.")
    prompt = spec.get("prompt")
    choices = spec.get("choices", [])
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 500 or "\0" in prompt:
        raise ValueError("Supply a question of 1 to 500 characters.")
    if not isinstance(choices, list) or len(choices) > 10:
        raise ValueError("Supply at most ten choices.")
    if any(not isinstance(item, str) or not item.strip() or len(item) > 120 or "\0" in item for item in choices):
        raise ValueError("Each choice must be a label of 1 to 120 characters.")
    labels = [item.strip() for item in choices]
    if len(set(labels)) != len(labels):
        raise ValueError("Choice labels must be distinct.")
    return {"prompt": prompt.strip(), "choices": labels}


# Pass the prompt and choices as data rather than inserting them into JXA.
_MAC_DIALOG = """function run(argv) {
    const app = Application.currentApplication();
    app.includeStandardAdditions = true;
    app.activate();
    try {
        if (argv.length > 1) {
            const choice = app.chooseFromList(argv.slice(1), {withTitle: "Kenna Ads", withPrompt: argv[0]});
            return choice === false ? "cancelled" : "answered:" + choice[0];
        }
        const reply = app.displayDialog(argv[0], {withTitle: "Kenna Ads", defaultAnswer: "",
            buttons: ["Cancel", "OK"], defaultButton: "OK", cancelButton: "Cancel"});
        return "answered:" + reply.textReturned;
    } catch (error) {
        if (error.errorNumber === -128 || /user canceled|user cancelled|\\(-128\\)/i.test(String(error))) return "cancelled";
        throw error;
    }
}
"""


def ask_local(spec):
    question = validate_question(spec)
    fallback = {"status": "host_question_required", **question}
    if sys.platform != "darwin":
        return fallback
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-l", "JavaScript", "-", question["prompt"], *question["choices"]],
            input=_MAC_DIALOG, capture_output=True, text=True, timeout=300,
        )
    except subprocess.TimeoutExpired:
        return {"status": "cancelled"}
    except OSError:
        return fallback
    if result.returncode:
        return fallback
    reply = result.stdout.rstrip("\r\n")
    if reply == "cancelled":
        return {"status": "cancelled"}
    if reply.startswith("answered:"):
        answer = reply.removeprefix("answered:").strip()
        if answer and (not question["choices"] or answer in question["choices"]):
            return {"status": "answered", "answer": answer}
    return fallback
