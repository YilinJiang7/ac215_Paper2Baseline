from __future__ import annotations

import os
import requests
import streamlit as st

BACKEND_URL = os.getenv("BACKEND_URL", "http://agent-backend:8000")

st.set_page_config(page_title="Paper2Baseline", layout="wide")
st.title("Paper2Baseline")
st.caption(
    "Upload papers, describe the experiment purpose, create Paper Skills, "
    "match papers to the purpose, then find or generate an initial codebase."
)

purpose = st.text_area(
    "Experiment purpose",
    height=140,
    placeholder=(
        "Example: I want to reproduce a constrained reinforcement-learning "
        "method for a combinatorial action space."
    ),
)

uploaded = st.file_uploader(
    "Research papers (PDF)",
    type=["pdf"],
    accept_multiple_files=True,
)

if st.button("Run pipeline", type="primary", disabled=not uploaded or not purpose.strip()):
    multipart = [
        ("files", (file.name, file.getvalue(), "application/pdf"))
        for file in uploaded
    ]

    with st.spinner("Running Paper-to-Skill, matching, and code search/generation..."):
        try:
            response = requests.post(
                f"{BACKEND_URL}/pipeline",
                data={"purpose": purpose},
                files=multipart,
                timeout=600,
            )
            response.raise_for_status()
            result = response.json()
            st.session_state["result"] = result
        except Exception as exc:
            detail = getattr(getattr(exc, "response", None), "text", str(exc))
            st.error(f"Pipeline failed: {detail}")

result = st.session_state.get("result")

if result:
    st.divider()
    st.header("1. Generated Paper Skills")

    for paper in result["papers"]:
        with st.expander(paper.get("title") or paper["paper_id"], expanded=True):
            st.write(paper.get("overall_summary", ""))
            if paper.get("capabilities"):
                st.write("**Capabilities / discovery tags**")
                st.write(", ".join(paper["capabilities"]))
            st.write("**Available resources**")
            st.code("\n".join(paper.get("available_resources", [])))

    st.header("2. Purpose Matching")

    for item in result["purpose_matches"]:
        label = item["decision"].replace("_", " ").title()
        st.subheader(f'{item["title"]} — {label}')
        st.write(item["reason"])
        st.write("**Resources loaded by Agent 2**")
        st.code("\n".join(item["selected_resources"]))

        if item.get("useful_aspects"):
            st.write("**Useful aspects**")
            for x in item["useful_aspects"]:
                st.write(f"- {x}")

        if item.get("mismatches_or_gaps"):
            st.write("**Mismatches / gaps**")
            for x in item["mismatches_or_gaps"]:
                st.write(f"- {x}")

    st.header("3. Code Discovery / Generation")

    code_result = result.get("code_result")
    if not code_result:
        st.info("No paper was judged relevant enough to continue to Agent 3.")
    elif code_result["mode"] == "existing_repository":
        st.success("Agent 3 found a likely existing implementation.")
        repos = code_result["repository_search"].get("repositories", [])
        for repo in repos:
            if repo["confidence"] >= 0.65:
                st.markdown(
                    f'- [{repo["html_url"]}]({repo["html_url"]}) '
                    f'— confidence {repo["confidence"]:.2f}'
                )
                st.caption(repo.get("reason", ""))
    else:
        generated = code_result["generated"]
        st.success("Generated a codebase and completed a review pass.")
        st.write(generated.get("summary", ""))

        if generated.get("assumptions"):
            st.write("**Assumptions**")
            for x in generated["assumptions"]:
                st.write(f"- {x}")

        review = generated.get("review")
        if review:
            with st.expander("Code review", expanded=review.get("status") == "needs_attention"):
                for change in review.get("changes", []):
                    st.write(f"- {change}")
                for issue in review.get("unresolved", []):
                    st.warning(issue)
                for error in review.get("python_syntax_errors", []):
                    st.warning(f"{error['path']}:{error['line']}: {error['message']}")
                st.caption("Code was reviewed; the generated program has not been executed.")

        st.write("**Generated files**")
        st.code("\n".join(generated.get("files", [])))

        run_id = generated["run_id"]
        try:
            zip_response = requests.get(
                f"{BACKEND_URL}/generated/{run_id}/download",
                timeout=60,
            )
            zip_response.raise_for_status()
            st.download_button(
                "Download generated codebase",
                data=zip_response.content,
                file_name=f"generated_code_{run_id}.zip",
                mime="application/zip",
            )
        except Exception as exc:
            st.warning(f"Could not prepare generated-code download: {exc}")

    with st.expander("Raw pipeline output / demo evidence"):
        st.json(result)
