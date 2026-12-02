from __future__ import annotations

import os
import requests
import streamlit as st

from agent4_ui import render_validation
from progress_ui import run_with_progress

BACKEND_URL = os.getenv("BACKEND_URL", "http://agent-backend:8000")


def clear_previous_results() -> None:
    for key in ("result", "pipeline_error", "submitted_purpose"):
        st.session_state.pop(key, None)


def new_experiment() -> None:
    clear_previous_results()
    st.session_state["purpose"] = ""
    # File uploaders cannot be assigned an empty value; a fresh widget clears them.
    st.session_state["upload_version"] = st.session_state.get("upload_version", 0) + 1


@st.cache_data(ttl=300, show_spinner=False)
def code_archive(backend_url: str, run_id: str) -> bytes:
    response = requests.get(f"{backend_url}/generated/{run_id}/download", timeout=60)
    response.raise_for_status()
    return response.content


st.set_page_config(page_title="Paper2Baseline · Research workspace", page_icon="📑", layout="wide")
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@500;600;700;800&display=swap');
/* Neutral editorial palette, with blue reserved for actions. */
.stApp {font-family: 'DM Sans', sans-serif; color: #2c3038; background-color: #f1efeb;
    background-image: linear-gradient(#77736b07 1px, transparent 1px), linear-gradient(90deg, #77736b07 1px, transparent 1px);
    background-size: 36px 36px;}
.block-container {max-width: 1180px; padding-top: 2rem; padding-bottom: 3rem;}
h1,h2,h3 {font-family: 'Manrope', sans-serif; color: #282d35; letter-spacing: -.035em;}
[data-testid="stHeader"] {background: transparent;}
.st-key-experiment_form, .st-key-empty_result {
    background: #fcfbf8; border: 1px solid #dedbd4 !important; border-radius: 18px !important;
    box-shadow: 0 5px 20px #292d3510;
}
.st-key-experiment_form {padding: 22px !important;}
.st-key-experiment_form h3 {font-size: 1.23rem; letter-spacing: -.025em;}
.st-key-new_experiment button[kind="secondary"] {background: #fcfbf8; color: #4d5867; border: 1px solid #bfc3c9; min-height: 46px; padding: 0 18px; box-shadow: none;}
.st-key-new_experiment button[kind="secondary"]:hover {background: #e9edf2; color: #314a6a; border-color: #8395ab;}
.st-key-new_experiment button p {font-size: .9rem; white-space: nowrap;}
[data-testid="stCaptionContainer"] {color: #797a7c;}
[data-testid="stTextArea"] textarea {border-radius: 10px; background: #f4f3ef; color: #30343b; border: 1px solid #e1ded7;}
[data-testid="stTextArea"] textarea:focus {border-color: #6d8aa5; box-shadow: 0 0 0 2px #6d8aa518;}
[data-testid="stFileUploaderDropzone"] {background: #f0f2f5; border: 1px dashed #b8c1ca; border-radius: 10px; padding: 24px 16px;}
.stButton > button, .stDownloadButton > button {border-radius: 9px; border-color: #d8d6d0;}
.stButton > button[kind="secondary"] {background: #fcfbf8; color: #47566b;}
.stButton > button[kind="secondary"]:hover {background: #eceff3; border-color: #9eacbd; color: #314a6a;}
.stButton > button[kind="primary"], .stDownloadButton > button {background: #3d5e85; border: none; color: white; min-height: 46px; font-weight: 600; padding-inline: 22px;}
.stButton > button[kind="primary"]:hover, .stDownloadButton > button:hover {background: #2e496a; color: white;}
.stButton > button[kind="primary"]:disabled {background: #dededb; color: #7a7f85;}
[data-testid="stMetric"] {background: #faf9f6; border: 1px solid #dfddd7; border-radius: 12px; padding: 16px 18px;}
[data-testid="stMetricValue"] {color: #343b48; font-family: 'Manrope', sans-serif; font-size: 1.7rem;}
[data-baseweb="tab-list"] {gap: 10px; background: #e8e6e1; padding: 5px 7px; border-radius: 10px;}
[data-baseweb="tab"] {color: #73747a; padding: 10px 13px; border-radius: 7px;}
[data-baseweb="tab"][aria-selected="true"] {background: #fcfbf8; color: #3d5e85; box-shadow: 0 1px 4px #30343b10;}
[data-baseweb="tab-highlight"] {background: transparent;}
[data-testid="stExpander"] {background: #faf9f6; border-radius: 10px;}
.brand-row {display: flex; align-items: center; justify-content: space-between; margin-bottom: 20px;}
.brand {font-family: 'Manrope', sans-serif; color: #30353e; font-weight: 800; font-size: 1.05rem; letter-spacing: -.03em;}
.brand-icon {display: inline-block; padding: 3px 8px; margin-right: 9px; border-radius: 7px; background: #333b48; color: #f3eee4; font-size: 1rem;}
.brand span.brand-two {color: #9c7859;}
.brand-note {color: #8b8883; font-size: .62rem; letter-spacing: .15em; font-weight: 600;}
.hero-panel {position: relative; overflow: hidden; border-radius: 18px; padding: 34px 38px; background: #292e38; border: 1px solid #343a46; box-shadow: 0 8px 22px #252a3214;}
.eyebrow {color: #b8b3a8; font-size: .65rem; font-weight: 600; letter-spacing: .19em; margin-bottom: 15px;}
.eyebrow::before {content: ''; display: inline-block; width: 18px; height: 1px; background: #c9ad88; vertical-align: middle; margin-right: 10px;}
.hero {position: relative; z-index: 1; color: #f5f1e9; font-family: 'Manrope', sans-serif; font-size: clamp(30px, 4vw, 44px); font-weight: 700; line-height: 1.2; letter-spacing: -.045em; margin: 0 0 17px; max-width: 680px;}
.hero em {font-family: Georgia, 'Times New Roman', serif; font-weight: 400; color: #d6bfa0; letter-spacing: -.04em;}
.subtitle {position: relative; z-index: 1; color: #b9bdc5; font-size: .91rem; line-height: 1.7; max-width: 580px; margin: 0;}
.paper-stack {position: absolute; right: 52px; top: 56px; width: 106px; height: 136px; transform: rotate(8deg); border: 1px solid #747a8555; border-radius: 8px; background: #333943; box-shadow: -10px 8px 0 -1px #303640, -10px 8px 0 0 #747a8540, -20px 16px 0 -1px #2d333d, -20px 16px 0 0 #747a8525;}
.paper-lines {position: absolute; top: 29px; left: 19px; width: 62px; height: 53px; border-top: 3px solid #d4c5af; background: repeating-linear-gradient(to bottom, transparent 0 12px, #929ba549 12px 13px);}
.paper-code {position: absolute; bottom: 14px; right: 14px; color: #c5b08f; font-family: monospace; font-size: 20px;}
.step {font-size: .76rem; line-height: 1.65; min-height: 94px; margin: 8px 0 3px; padding: 13px 15px; border-radius: 11px; color: #737376; border: 1px solid #e1ddd5; background: #ede9e2;}
.step-02 {background: #e9edf1; border-color: #dce1e7;}
.step-03 {background: #efe7e2; border-color: #e5dad3;}
.step-04 {background: #ece9f0; border-color: #dfdae5;}
.step b {color: #41454e; font-size: .78rem; font-weight: 600;}
.step-number {display: inline-block; color: #9b8367; font-family: monospace; font-size: .68rem; margin-right: 6px;}
.step-02 .step-number {color: #6c829d;}
.step-03 .step-number {color: #ab7e6b;}
.step-04 .step-number {color: #8a7a9d;}
.footer {color: #91908b; font-size: .72rem; margin-top: 28px; border-top: 1px solid #dcd8d0; padding-top: 16px;}
/* Small, quiet motion; honor the operating system's reduced-motion setting. */
.step {min-height: 137px; transition: transform 180ms ease, box-shadow 180ms ease, border-color 180ms ease;}
.step:hover {transform: translateY(-2px); box-shadow: 0 7px 15px #30343b0c; border-color: #bbb8b1;}
.step-meta {display: flex; align-items: center; justify-content: space-between; margin-bottom: 9px;}
.step-icon {display: inline-flex; color: #9b8367;}
.step-icon svg {width: 21px; height: 21px;}
.step-number {margin-right: 0; opacity: .85;}
.step-02 .step-icon {color: #6c829d;}
.step-03 .step-icon {color: #ab7e6b;}
.step-04 .step-icon {color: #8a7a9d;}
.step b {display: block; margin-bottom: 3px;}
.step-description {display: block;}
.stButton > button, .stDownloadButton > button {transition: background-color 160ms ease, box-shadow 160ms ease;}
.stButton > button[kind="primary"]:not(:disabled):hover {box-shadow: 0 3px 9px #3d5e8520;}
.paper-stack {animation: paper-arrive 650ms ease-out both;}
@keyframes paper-arrive {from {opacity: 0; transform: translateY(6px) rotate(5deg);} to {opacity: 1; transform: translateY(0) rotate(8deg);}}
@media (prefers-reduced-motion: reduce) {
    .step, .stButton > button, .stDownloadButton > button {transition: none;}
    .step:hover {transform: none;}
    .paper-stack {animation: none;}
}
@media (max-width: 950px) {.paper-stack {display: none;}}
@media (max-width: 700px) {.hero-panel {padding: 26px 24px;} .brand-note {display: none;} .step {min-height: auto;} .st-key-experiment_form {padding: 14px !important;}}
</style>
<div class="brand-row"><div class="brand"><span class="brand-icon">▧</span>Paper<span class="brand-two">2</span>Baseline</div><span class="brand-note">RESEARCH → IMPLEMENTATION</span></div>
<div class="hero-panel">
<div class="eyebrow">YOUR RESEARCH WORKSPACE</div>
<div class="hero">From research paper<br>to your next <em>baseline.</em></div>
<div class="subtitle">Read the methods. Find what matters. Build a starting point for your experiment — all in one workspace.</div>
<div class="paper-stack" aria-hidden="true"><div class="paper-lines"></div><span class="paper-code">&lt;/&gt;</span></div>
</div>
""", unsafe_allow_html=True)

# Inline decorative SVGs need no image downloads or icon-library dependency.
step_icons = [
    '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 12h8M8 16h6"/>',
    '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    '<path d="m8 6-6 6 6 6m8-12 6 6-6 6m-3-15-2 18"/>',
    '<path d="M9 3h6m-5 0v7l-6 9a1.3 1.3 0 0 0 1 2h14a1.3 1.3 0 0 0 1-2l-6-9V3M7 15h10"/><path d="m10 18 1 1 3-3"/>',
]
steps = st.columns(4)
for column, number, title, description, icon in zip(
    steps, ["01", "02", "03", "04"],
    ["Understand your papers", "Match your goal", "Find or build a baseline", "Validate generated code"],
    ["Extract structured, reusable Paper Skills", "Identify relevant methods and practical gaps", "Recommend a repository or generate reviewed code", "Prepare data, run checks, evaluate and attempt repair"],
    step_icons,
):
    svg = f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{icon}</svg>'
    column.markdown(f'<div class="step step-{number}"><div class="step-meta"><span class="step-icon">{svg}</span><span class="step-number">{number}</span></div><b>{title}</b><span class="step-description">{description}</span></div>', unsafe_allow_html=True)

with st.container(border=True, key="experiment_form"):
    left, right = st.columns([1.2, 1], gap="large")
    with left:
        st.subheader("1. Describe your experiment")
        st.caption("Tell us what you want to implement or reproduce.")
        purpose = st.text_area("Experiment purpose", key="purpose", height=160, label_visibility="collapsed", placeholder="I want to reproduce…\nInclude your task, preferred approach, and implementation needs.", on_change=clear_previous_results)

    with right:
        st.subheader("2. Add your papers")
        st.caption("Upload the research you want to explore.")
        uploaded = st.file_uploader("Research papers", type=["pdf"], accept_multiple_files=True, label_visibility="collapsed",
                                    key=f"papers_{st.session_state.get('upload_version', 0)}",
                                    on_change=clear_previous_results)
        st.caption(f"{len(uploaded)} paper(s) ready" if uploaded else "PDF files · Start with one paper for your first run")

st.write("")
submit_action, reset_action, _ = st.columns([1.35, 1.35, 3.3], gap="small")
generate_clicked = submit_action.button("Generate baseline →", type="primary",
                                        disabled=not uploaded or not purpose.strip(), width="stretch")
reset_action.button("New experiment", key="new_experiment", on_click=new_experiment,
                    width="stretch", help="Clear uploaded papers, experiment purpose, results and errors.")
if generate_clicked:
    multipart = [
        ("files", (file.name, file.getvalue(), "application/pdf"))
        for file in uploaded
    ]

    st.session_state.pop("result", None)
    st.session_state.pop("pipeline_error", None)
    try:
        result = run_with_progress(BACKEND_URL, purpose, multipart,
                                   float(os.getenv("PIPELINE_TIMEOUT", "3600")))
        if not isinstance(result, dict) or not isinstance(result.get("papers"), list) or not isinstance(result.get("purpose_matches"), list):
            raise ValueError("The backend returned an unexpected pipeline response.")
        st.session_state["result"] = result
        st.session_state["submitted_purpose"] = purpose
    except requests.Timeout:
        st.session_state["pipeline_error"] = "The request timed out. Processing may still be running on the server; check the backend logs before starting another run."
    except requests.ConnectionError:
        st.session_state["pipeline_error"] = "Could not connect to the backend. Check that the backend service is running and reachable."
    except Exception as exc:
        failed_response = getattr(exc, "response", None)
        detail = str(exc)
        if failed_response is not None:
            try:
                detail = failed_response.json().get("detail", failed_response.text)
            except (ValueError, AttributeError):
                detail = failed_response.text
        st.session_state["pipeline_error"] = f"Pipeline failed: {detail}"

if st.session_state.get("pipeline_error"):
    st.error(st.session_state["pipeline_error"])

result = st.session_state.get("result")

if result:
    st.divider()
    st.subheader("Your research, connected")
    m1, m2, m3 = st.columns(3)
    m1.metric("Papers processed", len(result["papers"]))
    m2.metric("Relevant papers", len(result.get("selected_paper_ids", [])))
    code_result = result.get("code_result")
    m3.metric("Code output", "Repository found" if (code_result or {}).get("mode") == "existing_repository" else "Generated" if code_result else "No match")
    if st.session_state.get("submitted_purpose"):
        st.caption(f"Results for: {st.session_state['submitted_purpose']}")
    skills_tab, relevance_tab, code_tab, validation_tab = st.tabs(["Paper Skills", "Relevance", "Code & download", "Run & evaluation"])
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
            st.info("Code generated. Check Run & evaluation for execution status and result quality.")
            st.write(generated.get("summary", ""))

            if generated.get("assumptions"):
                st.write("**Assumptions**")
                for x in generated["assumptions"]:
                    st.write(f"- {x}")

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
                    st.caption("Agent 3 performs static checks. Agent 4 results appear in Run & evaluation when available.")

            st.write("**Generated files**")
            st.code("\n".join(generated.get("files", [])))

            run_id = generated["run_id"]
            try:
                st.download_button(
                    "Download generated codebase",
                    data=code_archive(BACKEND_URL, run_id),
                    file_name=f"generated_code_{run_id}.zip",
                    mime="application/zip",
                )
            except Exception as exc:
                st.warning(f"Could not prepare generated-code download: {exc}")

    with validation_tab:
        render_validation(result.get("code_result"))

    with st.expander("Raw pipeline output / demo evidence"):
        st.json(result)

else:
    st.write("")
    with st.container(border=True, key="empty_result"):
        st.markdown("**A clear path from paper to implementation**")
        st.caption("Your Paper Skills, relevance assessment, and code will appear here after a successful run.")

st.markdown('<div class="footer">Paper2Baseline · Research to implementation &nbsp; / &nbsp; Review generated code before using it in an experiment.</div>', unsafe_allow_html=True)
