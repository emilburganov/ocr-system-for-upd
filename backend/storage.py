"""Local JSON output with exact decimal serialization."""

import simplejson as json


def write_json(path, value):
    content = json.dumps(value, ensure_ascii=False, indent=2, use_decimal=True) + "\n"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)
