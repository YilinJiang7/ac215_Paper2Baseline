from agent1.merge import local_id, merge_paper, other_name, render_markdown

PID = "9999.00001"


def unit(n, path, tag, skip=None, text="body text"):
    return {"unit_id": f"{PID}:u{n}", "paper_id": PID, "path": path, "tag": tag, "skip": skip,
            "char_span": [n * 100, n * 100 + 99], "text": text}


def fact(t, text):
    return {"type": t, "label": "note" if t == "other" else None, "text": text, "quote": f"quote for {text}"}


UNITS = [
    unit(0, ["Title"], None, skip="front_matter"),
    unit(1, ["Abstract"], "abstract", skip="verbatim", text="Abstract We propose a method."),
    unit(2, ["3 Method"], "method"),
    unit(3, ["4 Experiments"], "experiments"),
    unit(4, ["7 Broader Impact"], "other"),
    unit(5, ["A Appendix"], "other"),
    unit(6, ["B Extra"], "results"),  # no step 2 result
    unit(7, ["References"], None, skip="references"),
]
RESULTS = {
    f"{PID}:u2": {"summary": "The method.", "facts": [fact("hyperparameter", "lr 3e-4")],
                  "secondary_tags": [{"tag": "training", "quote": "we train with lr 3e-4"}]},
    f"{PID}:u3": {"summary": "The experiments.",
                  "facts": [fact("dataset", "CIFAR-10"), fact("result", "FID 3.17"), fact("hyperparameter", "batch 256")],
                  "secondary_tags": [{"tag": "data", "quote": "we use CIFAR-10"},
                                     {"tag": "training", "quote": "batch size 256"},
                                     {"tag": "results", "quote": "FID of 3.17"}]},
    f"{PID}:u4": {"summary": "Impact.", "facts": [], "secondary_tags": []},
    f"{PID}:u5": {"summary": "Appendix.", "facts": [fact("other", "extra")], "secondary_tags": []},
}


def test_ids_and_other_names():
    assert local_id(f"{PID}:u12") == "u12"
    taken = set()
    assert other_name("7 Broader Impact", taken) == "other-broader-impact"
    assert other_name("Appendix", taken) == "other-appendix"
    assert other_name("A Appendix", taken) == "other-appendix-2"


def test_primary_secondary_routing():
    m = merge_paper(UNITS, RESULTS)
    r = m["resources"]
    assert set(r) == {"abstract", "method", "training", "experiments", "data", "results",
                      "other-broader-impact", "other-appendix"}
    assert r["method"]["units"][0]["summary"] == "The method."
    training = r["training"]["units"]
    assert [e["unit_id"] for e in training] == ["u2", "u3"]  # document order
    assert all(e["match"] == "secondary" and "summary" not in e for e in training)
    assert training[0]["see"] == "method" and training[1]["see"] == "experiments"
    assert [f["text"] for f in training[1]["facts"]] == ["batch 256"]  # hyperparameter only
    assert [f["text"] for f in r["data"]["units"][0]["facts"]] == ["CIFAR-10"]
    assert [f["text"] for f in r["results"]["units"][0]["facts"]] == ["FID 3.17"]


def test_abstract_skipped_and_missing():
    m = merge_paper(UNITS, RESULTS)
    assert m["resources"]["abstract"]["units"][0]["verbatim"] == "We propose a method."
    assert m["missing"] == [f"{PID}:u6"]
    ids = [s["unit_id"] for s in m["sections"]]
    assert ids == ["u2", "u3", "u4", "u5"]  # abstract, skipped and missing units have no step 2 result


def test_primary_entries_come_first():
    units = [unit(1, ["1 Introduction"], "introduction"), unit(2, ["3 Method"], "method")]
    results = {f"{PID}:u1": {"summary": "Intro.", "facts": [], "secondary_tags": [{"tag": "method", "quote": "we propose a queue"}]},
               f"{PID}:u2": {"summary": "The method.", "facts": [], "secondary_tags": []}}
    entries = merge_paper(units, results)["resources"]["method"]["units"]
    assert [(e["unit_id"], e["match"]) for e in entries] == [("u2", "primary"), ("u1", "secondary")]


def test_available_resources_match_files():
    m = merge_paper(UNITS, RESULTS)
    assert set(m["available_resources"]) == set(m["resources"])
    assert m["available_resources"]["training"] == {"primary": [], "secondary": ["u2", "u3"]}
    assert m["available_resources"]["experiments"] == {"primary": ["u3"], "secondary": []}


def test_markdown():
    m = merge_paper(UNITS, RESULTS)
    md = render_markdown("training", m["resources"]["training"])
    assert md.startswith("# Training\n")
    assert "main entry: experiments" in md and "batch 256 (hyperparameter)" in md
    assert render_markdown("other-broader-impact", m["resources"]["other-broader-impact"]).startswith("# 7 Broader Impact")
