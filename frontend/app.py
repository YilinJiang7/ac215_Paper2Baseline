from __future__ import annotations

import os
import requests
import streamlit as st

BACKEND_URL = os.getenv("BACKEND_URL", "http://agent-backend:8000")

st.set_page_config(page_title="Paper2Baseline · Research workspace", page_icon="📑", layout="wide")
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@500;600;700;800&display=swap');
.stApp {font-family: 'DM Sans', sans-serif;}
.block-container {max-width: 1180px; padding-top: 2.6rem; padding-bottom: 4rem;}
h1,h2,h3 {font-family: 'Manrope', sans-serif; color: inherit; letter-spacing: -.035em;}
[data-testid="stHeader"] {background: transparent;}
[data-testid="stVerticalBlockBorderWrapper"] > div {border-radius: 18px !important;}
[data-testid="stTextArea"] textarea {border-radius: 12px;}
[data-testid="stFileUploaderDropzone"] {border: 1px dashed #6c9e99; border-radius: 14px;}
.stButton > button[kind="primary"], .stDownloadButton > button {background: #147d76; border: none; color: white; border-radius: 10px; min-height: 46px; font-weight: 600;}
.stButton > button[kind="primary"]:hover, .stDownloadButton > button:hover {background: #10655f; color: white;}
.stButton > button[kind="primary"]:disabled {background: #c6d9d7; color: #4c6765;}
[data-testid="stMetricValue"] {color: #3b9e95; font-size: 1.7rem;}
[data-baseweb="tab-list"] {gap: 24px; background: transparent;}
[data-baseweb="tab"] {color: inherit; padding: 12px 0;}
[data-baseweb="tab-highlight"] {background: #147d76;}
.eyebrow {color: #3b9e95; font-size: .72rem; font-weight: 700; letter-spacing: .16em; margin-bottom: 16px;}
.hero {font-family: 'Manrope', sans-serif; font-size: clamp(32px, 4vw, 49px); font-weight: 800; line-height: 1.16; letter-spacing: -.045em; margin: 0 0 16px; max-width: 820px;}
.subtitle {color: inherit; opacity: .72; font-size: 1.05rem; line-height: 1.7; max-width: 700px; margin-bottom: 28px;}
.brand {font-family: 'Manrope', sans-serif; font-weight: 800; font-size: 1.1rem; margin-bottom: 40px;}
.brand span {color: #3b9e95;}
.step {color: inherit; opacity: .72; font-size: .83rem; padding: 14px 0 25px;}
.step b {color: inherit; font-weight: 600;}
.footer {color: inherit; opacity: .65; font-size: .78rem; margin-top: 36px; border-top: 1px solid #80909855; padding-top: 18px;}
</style>
<div class="brand">▧ &nbsp;Paper<span>2</span>Baseline</div>
<div class="eyebrow">YOUR RESEARCH WORKSPACE</div>
<div class="hero">From research paper<br>to your next baseline.</div>
<div class="subtitle">Read the methods. Find what matters. Build a starting point for your experiment — all in one workspace.</div>
""", unsafe_allow_html=True)

steps = st.columns(3)
for column, number, title, description in zip(
    steps, ["01", "02", "03"],
    ["Understand the paper", "Match your goal", "Build your baseline"],
    ["Structured, reusable Paper Skills", "Relevant methods and practical gaps", "Find code or generate a reviewed draft"],
):
    column.markdown(f'<div class="step">{number} &nbsp; <b>{title}</b><br>{description}</div>', unsafe_allow_html=True)

with st.container(border=True):
    left, right = st.columns([1.2, 1], gap="large")
    with left:
        st.subheader("1. Describe your experiment")
        st.caption("Tell us what you want to implement or reproduce.")
        if st.button("Try an example · Offline reinforcement learning"):
            st.session_state["purpose"] = "I want to implement TD3+BC for offline reinforcement learning. Extract the policy objective, behavior cloning term, state normalization, and training hyperparameters, and find the official implementation."
        purpose = st.text_area("Experiment purpose", key="purpose", height=160, label_visibility="collapsed", placeholder="I want to reproduce…\nInclude your task, preferred approach, and implementation needs.")

    with right:
        st.subheader("2. Add your papers")
        st.caption("Upload the research you want to explore.")
        uploaded = st.file_uploader("Research papers", type=["pdf"], accept_multiple_files=True, label_visibility="collapsed")
        st.caption(f"{len(uploaded)} paper(s) ready" if uploaded else "PDF files · Start with one paper for your first run")

st.write("")
if st.button("Generate baseline →", type="primary", disabled=not uploaded or not purpose.strip()):
    multipart = [
        ("files", (file.name, file.getvalue(), "application/pdf"))
        for file in uploaded
    ]

    with st.spinner("Reading papers, matching your goal, and preparing code. This can take several minutes..."):
        try:
            response = requests.post(
                f"{BACKEND_URL}/pipeline",
                data={"purpose": purpose},
                files=multipart,
                timeout=float(os.getenv("PIPELINE_TIMEOUT", "900")),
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
    st.subheader("Your research, connected")
    m1, m2, m3 = st.columns(3)
    m1.metric("Papers processed", len(result["papers"]))
    m2.metric("Relevant papers", len(result.get("selected_paper_ids", [])))
    m3.metric("Code output", "Ready" if result.get("code_result") else "No match")
    skills_tab, relevance_tab, code_tab = st.tabs(["Paper Skills", "Relevance", "Code & download"])
    with skills_tab:

        for paper in result["papers"]:
            with st.expander(paper.get("title") or paper["paper_id"], expanded=False):
                st.write(paper.get("overall_summary", ""))
                if paper.get("capabilities"):
                    st.write("**Capabilities / discovery tags**")
                    st.write(", ".join(paper["capabilities"]))
                st.write("**Available resources**")
                st.code("\n".join(paper.get("available_resources", [])))

    with relevance_tab:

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

    with code_tab:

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
            st.success("Generated a codebase.")
            st.write(generated.get("summary", ""))

            if generated.get("assumptions"):
                st.write("**Assumptions**")
                for x in generated["assumptions"]:
                    st.write(f"- {x}")

            validation = code_result.get("validation")
            if validation:
                status = validation["status"]
                if status == "succeeded":
                    st.success("Agent 4 execution checks passed.")
                else:
                    st.warning(f"Agent 4 validation ended with {status}.")
                if validation.get("message"):
                    st.warning(validation["message"])
                with st.expander("Agent 4 execution results"):
                    for attempt in validation["attempts"]:
                        execution = attempt["execution"]
                        st.write(f"Run {execution['run_id']} · {attempt['outcome']}")
                        if report := attempt.get("evaluation_report"):
                            st.write(f"Evaluator: {report['verdict']} · {report['reason']}")
                            for suggestion in report.get("suggestions", []):
                                st.write(f"- {suggestion}")
                        elif attempt.get("evaluation_error"):
                            st.warning("Evaluator unavailable. Showing Runner checks.")
                        if execution.get("metrics_raw") is not None:
                            st.json(execution["metrics_raw"])
                        if attempt["outcome"] == "invalid_metrics":
                            st.warning(execution.get("metrics_error") or "Expected a non-empty metrics object.")
                        if execution.get("error_summary"):
                            st.warning(execution["error_summary"])
                        elif execution.get("message"):
                            st.write(execution["message"])

            review = generated.get("review")
            if review:
                with st.expander("Code review", expanded=review.get("status") == "needs_attention"):
                    if "writer_revisions" in review:
                        st.caption(f"Writer revisions completed: {review['writer_revisions']}")
                    for change in review.get("changes", []):
                        st.write(f"- {change}")
                    for issue in review.get("unresolved", []):
                        st.warning(issue)
                    for issue in review.get("artifact_errors", []):
                        st.warning(issue)
                    for error in review.get("python_syntax_errors", []):
                        st.warning(f"{error['path']}:{error['line']}: {error['message']}")
                    st.caption("Agent 3 performs static checks. Agent 4 results appear above when available.")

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

else:
    st.write("")
    with st.container(border=True):
        st.markdown("**A clear path from paper to implementation**")
        st.caption("Your Paper Skills, relevance assessment, and code will appear here after a successful run.")

st.markdown('<div class="footer">Paper2Baseline · Research to implementation &nbsp; / &nbsp; Review generated code before using it in an experiment.</div>', unsafe_allow_html=True)
