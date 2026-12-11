"""Tests for difycult.core.template_builder."""
import json
import os
import tempfile
import unittest

import yaml

from difycult.core.template_builder import (
    Graph,
    apply_layout,
    dump_template,
    env,
    env_variables,
    inline_schema,
    ref,
)


class TestTemplateBuilder(unittest.TestCase):
    def test_graph_factories_and_output(self):
        model = {"provider": "openai", "name": "gpt-4o", "mode": "chat", "completion_params": {}}
        g = Graph(id_prefix="1797", model=model)

        start = g.add(1, {"type": "start", "title": "Start", "variables": [{"variable": "q"}]}, x=80, y=200)
        doc = g.document_extractor(2, "Extract", start, x=300, y=200, safe_default=True)
        branch = g.if_else(3, "Check", [{"case_id": "true", "conditions": []}], x=520, y=200)
        code = g.code(
            4,
            "Parse",
            "parse",
            [("raw", [doc, "text"], "array[string]")],
            {"out": "string"},
            x=740,
            y=150,
            default={"out": ""},
        )
        schema = inline_schema({"$defs": {"Item": {"type": "string"}}, "type": "object", "properties": {"a": {"$ref": "#/$defs/Item"}}})
        llm = g.llm(5, "Summarize", "sys", f"{ref(code, 'out')} {env('API_KEY')}", x=960, y=150, schema=schema)

        g.connect(start, doc)
        g.connect(doc, branch)
        g.connect(branch, code, src_handle="true")
        g.connect(code, llm)

        self.assertEqual(len(g.nodes), 5)
        self.assertEqual(len(g.edges), 4)
        self.assertEqual(g.by_id[llm]["data"]["structured_output"]["schema"]["properties"]["a"], {"type": "string"})
        self.assertEqual(ref("1", "q"), "{{#1.q#}}")
        self.assertEqual(env("KEY"), "{{#env.KEY#}}")

        evs = env_variables([("API_KEY", "API key"), ("MODE", "Run mode")], "ns", values={"MODE": "fast"})
        self.assertEqual(evs[0]["value"], "")
        self.assertEqual(evs[1]["value"], "fast")

        with tempfile.TemporaryDirectory() as tmp:
            layout_path = os.path.join(tmp, "layout.json")
            with open(layout_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "viewport": {"x": 10, "y": 20, "zoom": 0.8},
                        "nodes": {start: {"position": {"x": 99, "y": 111}, "width": 300}},
                    },
                    f,
                )
            vp = apply_layout(g.nodes, layout_path, {"x": 0, "y": 0, "zoom": 1})
            self.assertEqual(vp["zoom"], 0.8)
            self.assertEqual(g.by_id[start]["position"], {"x": 99, "y": 111})
            self.assertEqual(g.by_id[start]["width"], 300)

            out_yml = os.path.join(tmp, "template.yml")
            dump_template({"workflow": {"environment_variables": evs, "graph": {"nodes": g.nodes, "edges": g.edges, "viewport": vp}}}, out_yml)
            with open(out_yml, encoding="utf-8") as f:
                loaded = yaml.safe_load(f)
            self.assertEqual(len(loaded["workflow"]["graph"]["nodes"]), 5)


if __name__ == "__main__":
    unittest.main()
