"""나라장터 입찰공고 / 사전규격공개 조회 화면 (Streamlit).

실행:  streamlit run app.py
"""
import calendar
import datetime as dt
import json
import logging
import re
from collections import Counter
from urllib.parse import quote_plus

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import g2b_collector as gc

# Streamlit Cloud 는 GitHub 에서 app.py 만 새로 읽고 g2b_collector 는 예전 것을 메모리에 남겨 둘 때가 있음
# → 이번 버전에 있어야 할 기능이 없으면 새 파일로 다시 읽음 (앱을 Reboot 하지 않아도 되게)
if getattr(gc, "VERSION", 0) < 3:
    import importlib
    gc = importlib.reload(gc)

# 날짜 열: 입찰은 게시일시(입찰마감일시), 사전규격은 사전규격공개일시(의견등록마감일시)
DATE_COL = "게시일시(마감일시)"
# 하나의 목록: 입찰공고목록 열을 기준으로, 사전규격공개 열을 같은 뜻의 칸에 맞춰 넣음
COLUMNS = ["No", "구분", "공고명(사업명)", "예산금액", "수요기관", DATE_COL, "진행상태", "낙찰방법",
           "업무구분", "공고구분", "번호", "공고기관", "단계", "세부절차", "담당자", "업체등록수"]
# 진행중 색: 입찰은 초록, 사전규격은 파랑
ING = {"입찰": {"row": "#e3f4e8", "cell": "#2e7d32"},
       "사전규격": {"row": "#e3edfb", "cell": "#1565c0"}}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
st.set_page_config(page_title="나라장터 입찰공고 조회", page_icon="📋", layout="wide")
cfg = gc.load_config()


def months_ago(d, months):
    y, m = d.year, d.month - months
    while m <= 0:
        m += 12
        y -= 1
    return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))


def biz_no(s):
    """사업자등록번호 2158735378 → 215-87-35378"""
    s = (s or "").replace("-", "")
    return f"{s[:3]}-{s[3:5]}-{s[5:]}" if len(s) == 10 and s.isdigit() else s


def split_list(text):
    return [t.strip() for t in text.replace("\n", ",").split(",") if t.strip()]


KST = dt.timezone(dt.timedelta(hours=9))   # Streamlit Cloud 서버는 UTC → 날짜·시각은 한국 시간으로


def kst_now():
    return dt.datetime.now(KST).replace(tzinfo=None)


def set_period(months):
    today = kst_now().date()
    st.session_state.period = (months_ago(today, months), today)
    st.session_state.period_btn = months   # 색을 칠할 기간 버튼 (달력으로 직접 고르면 None)


def reset_conditions():
    st.session_state.keywords = ", ".join(cfg["keywords"])
    st.session_state.agencies = ", ".join(cfg["agencies"])
    set_period(cfg.get("search_months", 6))
    st.session_state.exclude_done = cfg.get("exclude_done", True)
    st.session_state.exclude_spec_done = cfg.get("exclude_spec_done", True)


# ---------------------------------------------------------------- 기간 선택 (달력 2개)
# Streamlit 기본 달력은 한 번에 하나만 떠서, 시작일·종료일 달력을 나란히 띄우는 선택 창을 직접 만듦.
# 날짜를 누를 때마다 바로 st.session_state.period 에 반영됨 (기간 버튼으로 정한 값이 달력의 처음 선택값)
PERIOD_CSS = """
* { box-sizing: border-box; }
.lbl { font-size: 14px; margin-bottom: 4px; }
button, select, input { font: inherit; color: inherit; }
.field { width: 100%; height: 40px; display: flex; align-items: center; justify-content: space-between; padding: 0 12px;
  font-size: 14px; cursor: pointer; background: var(--st-secondary-background-color);
  border: 1px solid var(--st-border-color); border-radius: var(--st-base-radius, 8px); white-space: nowrap; }
.field:hover, .field:focus-visible { border-color: var(--st-primary-color); outline: none; }
.field svg { flex: none; margin-left: 8px; }
.panel { position: fixed; inset: auto; margin: 0; padding: 14px 16px; max-width: 96vw; max-height: 96vh; overflow: auto;
  background: var(--st-background-color); color: var(--st-text-color); border: 1px solid var(--st-border-color);
  border-radius: 10px; box-shadow: 0 8px 28px rgba(0,0,0,.18); font-family: var(--st-font); font-size: 14px; }
.cals { display: flex; flex-wrap: wrap; gap: 24px; }
.cal { width: 266px; }
.top { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; font-weight: bold; }
.top input { width: 120px; height: 32px; text-align: center; background: var(--st-secondary-background-color);
  border: 1px solid var(--st-border-color); border-radius: 6px; }
.top input.bad { border-color: #d32f2f; }
.nav { display: flex; align-items: center; justify-content: center; gap: 4px; margin-bottom: 6px; }
.nav button { width: 30px; height: 30px; border: 0; background: none; font-size: 20px; line-height: 1; cursor: pointer; border-radius: 6px; }
.nav button:hover { background: var(--st-secondary-background-color); }
.nav select { height: 30px; border: 1px solid transparent; background: var(--st-background-color); font-weight: bold; cursor: pointer; border-radius: 6px; }
.nav select:hover { border-color: var(--st-border-color); }
.grid { display: grid; grid-template-columns: repeat(7, 38px); }
.wd { text-align: center; font-size: 12px; opacity: .7; padding: 4px 0; }
.d { height: 34px; border: 0; background: none; cursor: pointer; padding: 0; }
.d:hover { box-shadow: inset 0 0 0 1px var(--st-primary-color); }
.sun { color: #d32f2f; } .sat { color: #1565c0; }
.in { background: #e8eefa; color: #2b2350; }
.today { text-decoration: underline; font-weight: bold; }
.sel { background: var(--st-primary-color); color: white; font-weight: bold; border-radius: 6px; }
.foot { display: flex; justify-content: flex-end; margin-top: 10px; }
.foot button { padding: 6px 18px; cursor: pointer; color: white; background: var(--st-primary-color); border: 0; border-radius: 6px; }
"""
PERIOD_JS = r"""
const pad = (n) => String(n).padStart(2, "0");
const iso = (y, m, d) => `${y}-${pad(m)}-${pad(d)}`;          // m 은 1~12
const lastDay = (y, m) => new Date(y, m, 0).getDate();
function parse(text) {                                         // "2026-06-29" · "20260629" · "2026/6/29" 모두 받음
  const m = text.trim().match(/^(\d{4})[-./]?(\d{1,2})[-./]?(\d{1,2})$/);
  if (!m || +m[2] < 1 || +m[2] > 12 || +m[3] < 1 || +m[3] > lastDay(+m[1], +m[2]) || +m[1] < 2000 || +m[1] > 2099) return null;
  return iso(+m[1], +m[2], +m[3]);
}
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function build(root) {
  const st = { range: ["", ""], view: [null, null], today: "", send: () => {} };
  const lbl = el("div", "lbl", "게시일자 / 진행일자"), field = el("button", "field"), txt = el("span");
  field.type = "button"; field.title = "누르면 시작일·종료일 달력이 함께 열립니다";
  const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), path = document.createElementNS(NS, "path");
  for (const [k, v] of [["width", 16], ["height", 16], ["viewBox", "0 0 24 24"], ["fill", "none"], ["stroke", "currentColor"], ["stroke-width", 2]]) svg.setAttribute(k, v);
  path.setAttribute("d", "M3 5h18v16H3zM3 10h18M8 2v5M16 2v5"); svg.appendChild(path);
  field.append(txt, svg);
  const panel = el("div", "panel"), cals = el("div", "cals"), foot = el("div", "foot"), done = el("button", "", "닫기");
  panel.setAttribute("popover", "auto"); done.type = "button"; done.onclick = () => panel.hidePopover();
  foot.append(done); panel.append(cals, foot); root.append(lbl, field, panel);
  field.popoverTargetElement = panel;

  function choose(i, date) {
    st.range[i] = date;
    if (st.range[0] > st.range[1]) { st.range[1 - i] = date; st.view[1 - i] = null; }   // 시작일이 종료일보다 늦어지면 같은 날로 맞춤
    st.view[i] = null;
    draw(); st.send([...st.range]);
  }
  const parts = ["시작일", "종료일"].map((name, i) => {
    const cal = el("div", "cal"), top = el("div", "top"), input = el("input"), nav = el("div", "nav"), grid = el("div", "grid");
    const prev = el("button", "", "‹"), next = el("button", "", "›"), ys = el("select"), ms = el("select");
    prev.type = next.type = "button"; prev.title = "이전 달"; next.title = "다음 달";
    input.setAttribute("aria-label", name); ys.setAttribute("aria-label", name + " 연도"); ms.setAttribute("aria-label", name + " 월");
    input.onchange = () => { const d = parse(input.value); input.classList.toggle("bad", !d); if (d) choose(i, d); };
    const move = (n) => { const [y, m] = st.view[i], t = new Date(y, m - 1 + n, 1); st.view[i] = [t.getFullYear(), t.getMonth() + 1]; draw(); };
    prev.onclick = () => move(-1); next.onclick = () => move(1);
    ys.onchange = () => { st.view[i][0] = +ys.value; draw(); };
    ms.onchange = () => { st.view[i][1] = +ms.value; draw(); };
    for (let m = 1; m <= 12; m++) { const o = el("option", "", m + "월"); o.value = m; ms.append(o); }
    top.append(el("span", "", name), input); nav.append(prev, ys, ms, next); cal.append(top, nav, grid); cals.append(cal);
    return { input, ys, ms, grid };
  });
  function draw() {
    txt.textContent = st.range.join("  ~  ");
    parts.forEach((p, i) => {
      if (!st.view[i]) st.view[i] = st.range[i].split("-").slice(0, 2).map(Number);
      const [y, m] = st.view[i], ty = +st.today.slice(0, 4);
      p.input.value = st.range[i]; p.input.classList.remove("bad");
      p.ys.replaceChildren();
      for (let v = Math.min(y, ty - 10); v <= Math.max(y, ty + 1); v++) { const o = el("option", "", v + "년"); o.value = v; p.ys.append(o); }
      p.ys.value = y; p.ms.value = m;
      p.grid.replaceChildren(...["일", "월", "화", "수", "목", "금", "토"].map((w, k) => el("div", "wd" + (k === 0 ? " sun" : k === 6 ? " sat" : ""), w)));
      const first = new Date(y, m - 1, 1).getDay();
      for (let k = 0; k < first; k++) p.grid.append(el("span"));
      for (let d = 1; d <= lastDay(y, m); d++) {
        const date = iso(y, m, d), k = (first + d - 1) % 7;
        const b = el("button", "d" + (k === 0 ? " sun" : k === 6 ? " sat" : ""), d);
        b.type = "button"; b.setAttribute("aria-label", date);
        if (date >= st.range[0] && date <= st.range[1]) b.classList.add("in");
        if (date === st.today) b.classList.add("today");
        if (date === st.range[i]) { b.classList.add("sel"); b.setAttribute("aria-pressed", "true"); }
        b.onclick = () => choose(i, date);
        p.grid.append(b);
      }
    });
  }
  function place() {                                            // 날짜 칸 바로 아래 (아래가 좁으면 화면 안으로 올림)
    const f = field.getBoundingClientRect(), w = panel.offsetWidth, h = panel.offsetHeight;
    panel.style.left = Math.max(8, Math.min(f.left, innerWidth - w - 8)) + "px";
    panel.style.top = Math.max(8, Math.min(f.bottom + 4, innerHeight - h - 8)) + "px";
  }
  const follow = (e) => { if (panel.matches(":popover-open") && !(e.target instanceof Node && panel.contains(e.target))) place(); };
  panel.addEventListener("beforetoggle", (e) => { if (e.newState === "open") { st.view = [null, null]; draw(); } });
  panel.addEventListener("toggle", (e) => { if (e.newState === "open") place(); });
  addEventListener("scroll", follow, true); addEventListener("resize", follow);
  st.draw = draw;
  st.destroy = () => { removeEventListener("scroll", follow, true); removeEventListener("resize", follow); };
  return st;
}
export default function (component) {
  const { data, parentElement, setTriggerValue } = component;
  let box = parentElement.querySelector(".period-box");
  if (!box) { box = el("div", "period-box"); parentElement.append(box); }
  const st = box.__st || (box.__st = build(box));               // 다시 그려져도 열린 달력을 그대로 둠
  st.send = (range) => setTriggerValue("picked", range);
  st.today = data.today;
  if (st.range.join() !== data.range.join()) { st.range = [...data.range]; st.view = [null, null]; }
  st.draw();
  return () => { if (!box.isConnected) st.destroy(); };
}
"""


def clear_period_btn():
    st.session_state.period_btn = None


def on_period_picked():
    a, b = st.session_state.period_picker.picked
    st.session_state.period = (dt.date.fromisoformat(a), dt.date.fromisoformat(b))
    clear_period_btn()


def period_input(box):
    v2 = getattr(st.components, "v2", None)
    if v2 is None:   # 오래된 Streamlit (1.51 미만) 은 기본 달력 하나로
        box.date_input("게시일자 / 진행일자", key="period", format="YYYY-MM-DD", on_change=clear_period_btn)
        return
    with box:
        v2.component("g2b_period", css=PERIOD_CSS, js=PERIOD_JS)(
            key="period_picker", on_picked_change=on_period_picked,
            data={"range": [d.isoformat() for d in st.session_state.period], "today": kst_now().date().isoformat()})


# ---------------------------------------------------------------- 상태 초기화
if "keywords" not in st.session_state:
    reset_conditions()
st.session_state.setdefault("result", None)        # 마지막 조회 결과
st.session_state.setdefault("partial", None)       # 조회 도중까지 모은 결과 (중지 시 표시)
st.session_state.setdefault("searching", False)

# ---------------------------------------------------------------- 검색 조건
st.title("나라장터 입찰공고 · 사전규격 조회")

with st.container(border=True):
    c1, c2 = st.columns(2)
    c1.text_input("검색어 (공고명·사업명)", key="keywords", help="쉼표(,)로 구분 · 하나라도 공고명/사업명에 포함되면 조회")
    c2.text_input("수요기관", key="agencies", help="쉼표(,)로 구분 · 수요기관 또는 공고기관 이름에 포함되면 조회")
    c3, c4, c5, c6, c7, c8 = st.columns([3, 1, 1, 1, 1, 1], vertical_alignment="bottom")
    period_input(c3)
    for col, label, m in ((c4, "1개월", 1), (c5, "3개월", 3), (c6, "6개월", 6), (c7, "1년", 12), (c8, "2년", 24)):
        col.button(label, key=f"period_{m}", on_click=set_period, args=(m,), width="stretch")
        # 누른 버튼에 색을 칠함 (처음 화면은 기본값 6개월 · 달력으로 날짜를 고르면 색 없음)
        if st.session_state.get("period_btn") == m:
            period_css = f".st-key-period_{m} button"
            st.html(f"<style>{period_css}, {period_css}:hover, {period_css}:focus, {period_css}:active "
                    "{background:#dce6f7 !important; border-color:#1b3e8f !important; color:#1b3e8f !important} "
                    f"{period_css} p {{color:#1b3e8f !important; font-weight:bold}}</style>")

    b1, b2, b3, b4 = st.columns([1, 1, 1, 5], vertical_alignment="center")
    chk = b4.container(horizontal=True, gap="medium", vertical_alignment="center")   # 두 체크박스를 붙여서 나란히
    search_clicked = b1.button("조회", type="primary", width="stretch")
    stop_clicked = b2.button("중지", width="stretch")
    b3.button("초기화", on_click=reset_conditions, width="stretch")
    chk.checkbox("완료제외", key="exclude_done", width="content",
                help="끝난 입찰공고를 목록에서 뺍니다. 입찰마감일시가 지난 항목은 상태가 '진행중'이어도 끝난 것으로 봅니다. "
                     "공고구분 '취소공고'는 일자와 상관없이 끝난 것으로 봅니다. 마감일시가 없으면 세부절차상태 '진행완료'. "
                     "체크를 풀면 바로 다시 보입니다. (다시 조회할 필요 없음)")
    chk.checkbox("사전규격완료제외", key="exclude_spec_done", width="content",
                help="끝난 사전규격을 목록에서 뺍니다. 의견등록마감일시가 지난 항목은 상태가 '게시중'이어도 끝난 것으로 봅니다. "
                     "마감일시가 없으면 진행상태 '마감'. 체크를 풀면 바로 다시 보입니다. (다시 조회할 필요 없음)")

# ---------------------------------------------------------------- 중지
# 조회 중에 [중지]를 누르면 Streamlit 이 진행 중인 조회를 끊고 화면을 다시 그립니다.
# 그때까지 모은 결과(partial)만 보여 주고 조회 이력은 저장하지 않습니다.
if stop_clicked and st.session_state.searching:
    st.session_state.searching = False
    part = st.session_state.partial or {"bids": [], "specs": []}
    st.session_state.result = {**part, "cancelled": True, "now": kst_now().strftime("%Y-%m-%d %H:%M")}

# ---------------------------------------------------------------- 조회
if search_clicked:
    keywords, agencies = split_list(st.session_state.keywords), split_list(st.session_state.agencies)
    period = st.session_state.period
    if not keywords or not agencies:
        st.warning("검색어와 수요기관을 입력해 주세요.")
    elif not isinstance(period, (tuple, list)) or len(period) != 2:
        st.warning("시작일과 종료일을 모두 선택해 주세요.")
    else:
        frm, to = period[0].strftime("%Y%m%d"), period[1].strftime("%Y%m%d")
        st.session_state.searching = True
        st.session_state.partial = None
        with st.status("조회 중입니다... (멈추려면 [중지])", expanded=True) as status:
            line = st.empty()

            def progress(msg, partial):
                st.session_state.partial = partial
                line.write(f"{msg} · 입찰공고 {len(partial['bids'])}건, 사전규격 {len(partial['specs'])}건 발견")

            try:
                res = gc.fetch_all(keywords, agencies, cfg.get("agency_aliases", {}), frm, to, progress)
            except Exception as e:   # 나라장터 접속 실패 등 → 앱이 멈추지 않고 안내만
                logging.exception("조회 실패")
                res = None
                status.update(label="조회 실패", state="error", expanded=False)
                st.error(f"**나라장터 조회에 실패했습니다.** ({type(e).__name__})\n\n"
                         "- 나라장터가 응답하지 않거나, 접속이 잠시 막혔을 수 있습니다. 몇 분 뒤 다시 [조회]해 주세요.\n"
                         "- Streamlit Cloud 등 해외 서버에서 실행 중이면 나라장터가 접속을 막을 수 있습니다. "
                         "계속 실패하면 국내 PC에서 `streamlit run app.py`로 실행해 주세요.")
            if res is not None:
                status.update(label=f"조회 완료 · 입찰공고 {len(res['bids'])}건, 사전규격 {len(res['specs'])}건",
                              state="complete", expanded=False)
        st.session_state.searching = False
        if res is not None:
            st.session_state.result = {**res, "cancelled": False, "now": kst_now().strftime("%Y-%m-%d %H:%M")}
            st.session_state.ing_filter = None   # 새로 조회하면 전체 보기로

# ---------------------------------------------------------------- 결과
res = st.session_state.result
if res is None:
    st.info("검색 조건을 확인하고 [조회]를 눌러 주세요.")
    st.stop()

if res["cancelled"]:
    st.warning("조회를 중지했습니다. 중지 전까지 찾은 항목만 표시합니다. (조회 이력은 저장하지 않음)")
else:
    st.caption(f"조회 시각: {res['now']}")


def unify(r, kind):
    """입찰공고·사전규격 행을 하나의 목록 열로 맞춤."""
    if kind == "입찰":
        return {**r, "구분": "입찰", "공고구분": r["구분"], "번호": r["입찰공고번호"],
                DATE_COL: r["게시일시(입찰마감일시)"], "진행상태": r["세부절차상태"],
                "담당자": "", "업체등록수": ""}
    return {**r, "구분": "사전규격", "공고구분": "-", "번호": r["사전규격등록번호"],
            # 사전규격은 마감일시 대신 의견등록마감일시
            DATE_COL: f"{r.get('사전규격공개일시') or r['진행일자']} ({r.get('마감일시') or '-'})", "단계": "사전규격", "세부절차": "-",
            "낙찰방법": "-"}   # 사전규격 단계에는 낙찰방법이 아직 없음


rows = [unify(r, "입찰") for r in res["bids"]] + [unify(r, "사전규격") for r in res["specs"]]

# 진행중/완료는 마감일시(사전규격은 의견등록마감일시)를 먼저 봄. 상태 글자와 상관없이
#   마감 전 → 진행중, 마감 지남 → 완료.  마감일시가 없을 때만 나라장터 상태로 판단.
# 화면을 그릴 때마다 지금 시각(한국 시간)으로 다시 판단함. (Streamlit Cloud 서버는 UTC라서 +9시간)
NOW = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).replace(tzinfo=None)


def deadline(r):
    try:
        return dt.datetime.strptime((r.get("마감일시") or "").strip()[:16], "%Y/%m/%d %H:%M")
    except ValueError:   # 마감일시 없음
        return None


for r in rows:
    d = deadline(r)
    if d is not None:
        r["진행중"] = d >= NOW
        r["완료"] = d < NOW
    else:
        r["완료"] = r["진행상태"] == ("진행완료" if r["구분"] == "입찰" else "마감")
    if "취소" in (r.get("공고구분") or ""):   # 취소공고는 일자와 상관없이 완료
        r["진행중"], r["완료"] = False, True


def is_done(r):
    """끝난 항목: 마감일시가 지난 항목. (마감일시가 없으면 입찰 '진행완료', 사전규격 '마감')"""
    return r["완료"]


def excluded(r):
    """[완료제외]는 입찰, [사전완료제외]는 사전규격의 끝난 항목을 뺌."""
    on = st.session_state.exclude_done if r["구분"] == "입찰" else st.session_state.exclude_spec_done
    return on and is_done(r)


n_done = sum(excluded(r) for r in rows)
rows = [r for r in rows if not excluded(r)]
# 정렬: 입찰 진행중 → 사전규격 게시중 → 나머지. 각 묶음 안에서는 게시일자(사전규격은 진행일자) 최신순
rows.sort(key=lambda r: r["날짜"], reverse=True)
rows.sort(key=lambda r: (not r["진행중"], r["구분"] != "입찰" if r["진행중"] else 0))

n_bid_ing = sum(r["진행중"] for r in rows if r["구분"] == "입찰")
n_spec_ing = sum(r["진행중"] for r in rows if r["구분"] == "사전규격")
n_bid = sum(r["구분"] == "입찰" for r in rows)
st.markdown(f"총 **{len(rows)}**건 (입찰 {n_bid}건 · 사전규격 {len(rows) - n_bid}건)"
            + (f" · 완료(마감일시 지남 등) {n_done}건 제외됨" if n_done else ""))

# ---- 필터 버튼: [전체] [입찰 진행중] [사전규격 게시중] · 누르면 그 항목만 보여 줌 (다시 누르면 전체)
flt = st.session_state.get("ing_filter")   # None=전체, "입찰", "사전규격"


def set_filter(v):
    st.session_state.ing_filter = None if st.session_state.get("ing_filter") == v else v


css = []
for k, color in (("f_all", "#455a64"), ("f_bid", ING["입찰"]["cell"]), ("f_spec", ING["사전규격"]["cell"])):
    active = {"f_all": None, "f_bid": "입찰", "f_spec": "사전규격"}[k] == flt
    # 누른 직후(:focus/:active)에도 색이 바뀌지 않도록 !important
    css.append(f".st-key-{k} button, .st-key-{k} button:focus, .st-key-{k} button:active, "
               f".st-key-{k} button:focus:not(:active) {{background:{color} !important; color:white !important; "
               f"border:3px solid {'#ffb300' if active else color} !important; "
               f"opacity:{1 if active else 0.55}; font-weight:bold}}"
               f".st-key-{k} button:hover {{opacity:1; border-color:#ffb300 !important}}"
               f".st-key-{k} button p {{color:white !important}}")
st.markdown(f"<style>{''.join(css)}</style>", unsafe_allow_html=True)
f1, f2, f3, _ = st.columns([1, 1.3, 1.5, 4])
f1.button(f"전체 {len(rows)}", key="f_all", on_click=set_filter, args=(None,), width="stretch")
f2.button(f"입찰 진행중 {n_bid_ing}", key="f_bid", on_click=set_filter, args=("입찰",), width="stretch")
f3.button(f"사전규격 게시중 {n_spec_ing}", key="f_spec", on_click=set_filter, args=("사전규격",),
          width="stretch")
st.caption("진행중 = 입찰은 세부절차상태 '진행중', 사전규격은 진행상태 '게시중'(의견 접수 중), "
           "단 마감일시(사전규격은 의견등록마감일시)가 있으면 마감 전은 진행중, 지나면 완료로 봅니다 · 목록 맨 위에 모아 표시합니다. "
           "게시일시(마감일시) 글자가 빨간색이면 마감까지 3일 이내입니다. "
           "위 버튼을 누르면 해당 항목만 보이고, 다시 누르면 전체가 보입니다. "
           "공고명을 누르면 나라장터 상세 화면이 새 탭으로 열리고, 공고명 말고 다른 칸을 누르면 오른쪽에 "
           f"최근 {gc.HISTORY_YEARS}년 선정업체 이력이 나옵니다.")

shown = rows if flt is None else [r for r in rows if r["진행중"] and r["구분"] == flt]
if not shown:
    st.info("해당 항목이 없습니다.")
    st.stop()


SEL_COLOR = "#e6e0f5"   # 고른 행 (눈에 편한 연보라 · 진행중 초록/파랑과 구분) · 오른쪽 이력을 보고 있는 행 (좌우로 스크롤해도 어느 줄인지 보이도록 줄 전체를 칠함)


def title_link(r):
    """공고명 칸 값: 나라장터 상세 주소 뒤 '#' 에 공고명을 붙여 둠. 표에는 '#' 뒤의 공고명만 링크로 보임.
    오른쪽 이력을 보고 있는 행은 공고명 앞에 ▶ 를 붙임."""
    title = ("▶ " if sel is not None and r["key"] == sel["key"] else "") + r["제목"]
    return f"{r.get('상세링크') or 'https://www.g2b.go.kr/'}#{title}"


SOON_COLOR = "#d32f2f"   # 마감 3일 이내: 게시일시(마감일시) 글자만 빨간색


def closing_soon(r):
    """마감일시(사전규격은 의견등록마감일시)가 지금부터 3일 이내로 남은 항목."""
    d = deadline(r)
    return d is not None and NOW <= d <= NOW + dt.timedelta(days=3)


def style(row):
    r = shown[row.name]
    if sel is not None and r["key"] == sel["key"]:
        out = [f"background-color: {SEL_COLOR}; color: #2b2350; font-weight: bold"] * len(row)
    elif r["진행중"]:
        c = ING[r["구분"]]
        out = [f"background-color: {c['cell']}; color: white; font-weight: bold"
               if col in ("구분", "진행상태") else f"background-color: {c['row']}" for col in row.index]
    else:
        out = [""] * len(row)
    if closing_soon(r):   # 배경은 그대로 두고 마감일시 칸 글자색만 바꿈
        i = list(row.index).index(DATE_COL)
        out[i] = (out[i] + "; " if out[i] else "") + f"color: {SOON_COLOR}; font-weight: bold"
    return out


# ---- 화면 나눔: 처음에는 목록만 전체 폭으로 보이고, 목록에서 공고명이 아닌 칸을 누르면
#      오른쪽에 선정업체 이력이 열림 (그래서 목록을 그리기 전에 누른 칸을 먼저 확인함)
grid_key = f"grid_{flt}"


def clicked_row(state):
    """표에서 누른 칸의 행 번호. 공고명 칸은 링크라서 이력 열기로 치지 않음."""
    selection = (state.get("selection") if isinstance(state, dict) else getattr(state, "selection", None)) or {}
    cells = selection.get("cells") if isinstance(selection, dict) else getattr(selection, "cells", None)
    for cell in cells or []:
        row, col = (cell.get("row"), cell.get("column")) if isinstance(cell, dict) else (cell[0], cell[1])
        if isinstance(col, int):
            col = COLUMNS[col] if 0 <= col < len(COLUMNS) else ""
        if col != "공고명(사업명)" and row is not None and 0 <= row < len(shown):
            return row
    return None


def close_history():
    """[이력 닫기]: 오른쪽을 숨기고 표의 선택도 지움 (같은 칸을 다시 누르면 다시 열림)."""
    st.session_state.hist_key = None
    st.session_state[grid_key] = {"selection": {"rows": [], "columns": [], "cells": []}}


i = clicked_row(st.session_state.get(grid_key))
if i is not None:
    st.session_state.hist_key = shown[i]["key"]
sel = next((r for r in shown if r["key"] == st.session_state.get("hist_key")), None)

# 왼쪽 목록 / 오른쪽 이력 사이의 세로 막대를 마우스로 끌어 폭을 바꿈 (바꾼 비율은 브라우저에 기억)
SPLITTER_CORE = """
(() => {
  const doc = document, win = window;
  if (win.__g2bUi) return;                 // 한 번만 설치 (다시 그려져도 아래 감시가 막대를 다시 붙임)
  win.__g2bUi = true;
  // ---- 왼쪽 목록 표의 스크롤 위치 기억: 표를 누르면 화면이 나뉘면서 표가 새로 그려져 맨 위로 가는 것을 막음
  const saved = {};
  const gridKey = (box) => [...box.classList].find(c => c.startsWith("st-key-listgrid_"));
  doc.addEventListener("scroll", (e) => {
    const t = e.target;
    if (!t || !t.classList || !t.classList.contains("dvn-scroller")) return;
    const box = t.closest('[class*="st-key-listgrid_"]');
    if (!box) return;
    const k = gridKey(box), s = saved[k];
    if (s && s.el !== t) return;          // 새로 그려진 표가 아직 제자리로 돌아오기 전의 0 값은 무시
    saved[k] = {top: t.scrollTop, left: t.scrollLeft, el: t};
  }, true);
  // 목록 표를 누르는 순간의 페이지 스크롤 위치도 기억했다가, 화면이 다시 그려진 뒤 잠깐 동안 그 위치로 되돌림
  const pageScroller = () => doc.querySelector('[data-testid="stMain"]') || doc.scrollingElement;
  let pending = null;
  doc.addEventListener("pointerdown", (e) => {
    if (e.target && e.target.closest && e.target.closest('[class*="st-key-listgrid_"]')) {
      const m = pageScroller();
      pending = {top: m ? m.scrollTop : 0, until: Date.now() + 4000};
    }
  }, true);
  function keepPage() {
    if (!pending) return;
    if (Date.now() > pending.until) { pending = null; return; }
    const m = pageScroller();
    if (m && Math.abs(m.scrollTop - pending.top) > 2) m.scrollTop = pending.top;
  }
  doc.addEventListener("wheel", () => { pending = null; }, true);   // 사용자가 직접 스크롤하면 되돌리기 멈춤
  doc.addEventListener("scroll", (e) => { if (pending && e.target === pageScroller()) keepPage(); }, true);
  function restoreScroll() {
    keepPage();
    for (const box of doc.querySelectorAll('[class*="st-key-listgrid_"]')) {
      const k = gridKey(box), s = saved[k], sc = box.querySelector(".dvn-scroller");
      if (!s || !sc || sc === s.el) continue;
      s.el = sc;
      const go = (n) => {                  // 표가 다 그려질 때까지 몇 번 다시 맞춤
        sc.scrollTop = s.top; sc.scrollLeft = s.left;
        if (n > 0 && (Math.abs(sc.scrollTop - s.top) > 2 || Math.abs(sc.scrollLeft - s.left) > 2))
          win.requestAnimationFrame(() => go(n - 1));
      };
      go(60);
    }
  }
  // 목록 표 세로 길이 · 위치
  //  - 표 높이는 브라우저 창 높이에 맞춤 (행이 적으면 행 수만큼만 · 표 안쪽은 바깥 상자 높이를 따라 다시 그려짐)
  //  - 이력이 열려 있으면 목록 표가 화면 위쪽에 붙어(sticky) 따라 내려옴
  //    → 오른쪽 이력을 보려고 화면을 내려 조회 조건이 안 보여도, 목록 제목 줄(열 이름)은 계속 보임
  let watchedRight = null;
  const ro = win.ResizeObserver ? new win.ResizeObserver(() => fitGrid()) : null;
  function fitGrid() {
    const box = doc.querySelector('[class*="st-key-listgrid_"]');
    const rz = box && box.querySelector('[data-testid="stDataFrameResizable"]');
    if (!rz) return;
    const right = doc.querySelector(".st-key-split_right");
    if (ro && right !== watchedRight) { ro.disconnect(); if (right) ro.observe(right); watchedRight = right; }
    const hd = doc.querySelector('[data-testid="stHeader"]');
    const stickTop = Math.max(0, hd ? hd.getBoundingClientRect().bottom : 0) + 8;   // Streamlit 맨 위 머리줄 바로 아래
    // sticky 는 바로 위 부모 안에서만 움직이므로, 오른쪽 이력 칸만큼 긴 왼쪽 칸 바로 아래의 상자에 붙임
    let pin = doc.querySelector(".st-key-split_left");
    if (pin && pin.parentElement && pin.parentElement.dataset.testid === "stLayoutWrapper") pin = pin.parentElement;
    if (pin && pin.style.position !== "sticky") {
      pin.style.position = "sticky"; pin.style.top = stickTop + "px"; pin.style.zIndex = "5";
    }
    const full = parseFloat(rz.style.maxHeight) || Infinity;   // 모든 행이 다 보이는 높이
    let want = right ? win.innerHeight - stickTop - 16 : win.innerHeight - 140;
    want = Math.round(Math.min(full, Math.max(300, want)));
    if (Math.abs(rz.getBoundingClientRect().height - want) > 2) rz.style.height = want + "px";
  }
  win.addEventListener("resize", () => fitGrid());
  const KEY = "g2b_split_pct";
  const getPct = () => Math.min(80, Math.max(25, parseFloat(win.localStorage.getItem(KEY)) || 60));
  function apply() {
    restoreScroll();
    fitGrid();
    const marker = doc.querySelector(".st-key-split_left");
    if (!marker) return;
    const lcol = marker.closest('[data-testid="stColumn"], [data-testid="column"]');
    const block = lcol && lcol.parentElement;
    const rcol = lcol && lcol.nextElementSibling;
    if (!block || !rcol) return;
    const pct = getPct();
    lcol.style.flex = `0 0 calc(${pct}% - 1rem)`; lcol.style.minWidth = "0"; lcol.style.position = "relative";
    rcol.style.flex = "1 1 0"; rcol.style.minWidth = "0";
    if (lcol.querySelector(":scope > .g2b-splitter")) return;
    const bar = doc.createElement("div");
    bar.className = "g2b-splitter"; bar.title = "끌어서 목록/이력 폭 조절 (두 번 누르면 원래대로)";
    bar.style.cssText = "position:absolute;top:0;right:-1.4rem;width:1.3rem;height:100%;cursor:col-resize;z-index:50;" +
                        "display:flex;justify-content:center;align-items:flex-start;";
    // (스크립트 안에 태그 모양 글자가 있으면 Streamlit 이 스크립트를 지워 버려서 createElement 로 만듦)
    const line = doc.createElement("div");
    line.style.cssText = "width:6px;height:100%;min-height:300px;border-radius:3px;background:#b8c2d3;" +
                         "box-shadow:inset 0 0 0 1px #9aa6ba;transition:background .15s";
    const grip = doc.createElement("div");   // 가운데 손잡이 (⋮)
    grip.textContent = "⋮";
    grip.style.cssText = "position:absolute;top:120px;width:1.3rem;height:44px;display:flex;align-items:center;" +
                         "justify-content:center;background:#fff;border:1px solid #9aa6ba;border-radius:6px;" +
                         "color:#4a5568;font-weight:bold;font-size:18px;box-shadow:0 1px 3px rgba(0,0,0,.15)";
    bar.appendChild(line); bar.appendChild(grip);
    bar.onmouseenter = () => { line.style.background = "#1c3f94"; grip.style.borderColor = "#1c3f94"; };
    bar.onmouseleave = () => { line.style.background = "#b8c2d3"; grip.style.borderColor = "#9aa6ba"; };
    bar.ondblclick = () => { win.localStorage.removeItem(KEY); apply(); win.dispatchEvent(new Event("resize")); };
    bar.onmousedown = (e) => {
      e.preventDefault();
      doc.body.style.userSelect = "none"; doc.body.style.cursor = "col-resize";
      const move = (ev) => {
        const r = block.getBoundingClientRect();
        const pct = Math.min(80, Math.max(25, (ev.clientX - r.left) / r.width * 100));
        win.localStorage.setItem(KEY, pct.toFixed(1));
        lcol.style.flex = `0 0 calc(${pct}% - 1rem)`;
      };
      const up = () => {
        doc.removeEventListener("mousemove", move); doc.removeEventListener("mouseup", up);
        doc.body.style.userSelect = ""; doc.body.style.cursor = "";
        win.dispatchEvent(new Event("resize"));   // 표가 새 폭에 맞게 다시 그려지도록
      };
      doc.addEventListener("mousemove", move); doc.addEventListener("mouseup", up);
    };
    lcol.appendChild(bar);
  }
  new win.MutationObserver(apply).observe(doc.body, {childList: true, subtree: true});
  apply();
})();
"""
# 컴포넌트(iframe)는 이력을 닫으면 사라지므로, 실제 코드는 앱 화면(부모 문서)에 script 로 심어 계속 살아 있게 함
SPLITTER_JS = ("<script>(() => { const p = window.parent; if (!p || p.__g2bUi) return;"
               " const s = p.document.createElement('script'); s.textContent = " + json.dumps(SPLITTER_CORE) +
               "; p.document.head.appendChild(s); })();</script>")

# 스크립트는 높이 0 짜리 컴포넌트(iframe)에서 실행 → Streamlit 버전과 상관없이 동작 (Cloud 포함)
# (구분선은 이력이 열렸을 때만 붙고, 목록 스크롤 위치 기억은 항상 동작)
components.html(SPLITTER_JS, height=0)
if sel is None:
    left, right = st.container(), None
else:
    lc, rc = st.columns([3, 2], gap="medium")
    left, right = lc.container(key="split_left"), rc.container(key="split_right")
with left:
    df = pd.DataFrame([{**{c: r.get(c, "") for c in COLUMNS}, "No": i, "공고명(사업명)": title_link(r)}
                       for i, r in enumerate(shown, 1)], columns=COLUMNS)
    # No·구분·공고명은 고정(pinned) → 좌우로 스크롤해도 어떤 사업인지 항상 보임
    # listgrid_ 상자: 표를 눌러 다시 그려져도 스크롤 위치를 그대로 두기 위한 표시 (위 스크립트가 사용)
    st.container(key=f"listgrid_{flt or 'all'}").dataframe(df.style.apply(style, axis=1), hide_index=True, width="stretch",
                 height=min(640, 42 + 36 * len(shown)),   # 행이 적으면 표도 작게
                 on_select="rerun", selection_mode="single-cell", key=grid_key,
                 column_config={"No": st.column_config.NumberColumn(width=40, pinned=True),   # 세 자리 숫자가 보이는 최소 폭
                                "구분": st.column_config.TextColumn(pinned=True),
                                "공고명(사업명)": st.column_config.LinkColumn(
                                    "공고명(사업명)", display_text=r"#(.+)$", pinned=True,
                                    width="medium" if sel is not None else "large",   # 이력이 열려 좁아지면 조금 줄임
                                    help="누르면 나라장터 상세 화면이 새 탭으로 열립니다"),
                                "예산금액": st.column_config.TextColumn(width=110),
                                DATE_COL: st.column_config.TextColumn(
                                    help="입찰: 게시일시 (입찰마감일시) / 사전규격: 사전규격공개일시 (의견등록마감일시) · "
                                         "빨간 글자 = 마감까지 3일 이내")})


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def winner_history(term, agency):
    """같은 검색어·기관이면 6시간 동안 다시 조회하지 않음 (지난 개찰결과는 바뀌지 않음)."""
    return gc.fetch_history(term, agency, cfg.get("agency_aliases", {}))


if right is not None:
    with right:
        st.button("✕ 이력 닫기", key="close_hist", on_click=close_history)
        with st.container(border=True):
            top, btn = st.columns([3, 1.3], vertical_alignment="center")
            top.markdown(f"**{sel['제목']}**  \n{sel['구분']} · {sel['번호']} · {sel['수요기관']}")
            if sel.get("상세링크"):
                btn.link_button("나라장터 상세 ↗", sel["상세링크"], width="stretch")
            with st.expander("요약"):
                st.text(sel["요약"])

        st.markdown(f"##### 최근 {gc.HISTORY_YEARS}년 선정업체 이력")
        agency = gc._match_agency([sel.get("수요기관"), sel.get("공고기관")],
                                  split_list(st.session_state.agencies), cfg.get("agency_aliases", {}))
        k = sel["key"]
        t1, t2 = st.columns([3, 1.3], vertical_alignment="bottom")
        term = t1.text_input("과거 공고 검색어", value=gc.history_term(sel["제목"]), key=f"hterm_{k}",
                             help="사업명에서 연도·(긴급)·(2차) 같은 해마다 바뀌는 말을 뺀 것입니다. "
                                  "결과가 적으면 더 짧게, 엉뚱한 사업이 섞이면 더 길게 고쳐 보세요.")
        same = t2.checkbox("같은 수요기관만", value=bool(agency), key=f"hsame_{k}", disabled=not agency,
                           help=f"수요기관이 '{agency}'(예전 이름 포함)인 공고만 봅니다." if agency else None)
        if len(term.strip()) < 2:
            st.warning("검색어를 두 글자 이상 넣어 주세요.")
        else:
            try:
                with st.spinner(f"나라장터 개찰결과 {gc.HISTORY_YEARS}년치 조회 중… (5초 안팎)"):
                    hist = winner_history(term.strip(), agency if same else None)
                    short = gc.short_term(term.strip())
                    if not hist and short:   # 없으면 시스템 이름(첫 낱말)만으로 한 번 더
                        hist = winner_history(short, agency if same else None)
                        if hist:
                            st.caption(f"'{term.strip()}' 로는 결과가 없어 **'{short}'** 로 찾았습니다.")
            except gc.G2BError as e:
                hist = None
                st.error(f"{e} 잠시 후 다시 눌러 주세요.")
            if hist is not None and not hist:
                st.info(f"최근 {gc.HISTORY_YEARS}년 개찰결과가 없습니다. 검색어를 줄이거나 바꿔 보세요.")
            elif hist:
                wins = Counter(h["1순위 업체"] for h in hist if h["1순위 업체"])
                if wins:
                    st.markdown("**업체별 선정 횟수**  \n" + " · ".join(f"{n} **{c}회**" for n, c in wins.most_common()))
                # 좁은 오른쪽 칸에서 업체가 먼저 보이도록 업체·결과·금액을 앞에, 공고명은 뒤에
                hdf = pd.DataFrame([{"개찰일": h["개찰일"], "1순위 업체": h["1순위 업체"] or "-", "결과": h["결과"],
                                     "투찰금액": h["투찰금액"], "투찰률": h["투찰률"], "참가": h["참가업체수"],
                                     "공고명": f"{h['상세링크']}#{h['공고명']}", "수요기관": h["수요기관"]}
                                    for h in hist])

                # 이력 표의 줄(공고명 칸 제외)을 누르면 그 공고의 투찰 업체가 아래에 나옴.
                # 처음에는 가장 최근 개찰완료 공고. 고른 줄은 노란색으로 표시 (아래 내용과 늘 맞음)
                hkey = f"hist_{k}_{term.strip()}"
                pick_key = hkey + "_pick"
                hstate = st.session_state.get(hkey)
                hsel = (hstate.get("selection") if isinstance(hstate, dict) else getattr(hstate, "selection", None)) or {}
                hcells = (hsel.get("cells") if isinstance(hsel, dict) else getattr(hsel, "cells", None)) or []
                for c in hcells:
                    row, col = (c.get("row"), c.get("column")) if isinstance(c, dict) else (c[0], c[1])
                    if isinstance(col, int):
                        col = hdf.columns[col] if 0 <= col < len(hdf.columns) else ""
                    if col != "공고명" and row is not None and 0 <= row < len(hist):
                        st.session_state[pick_key] = row
                hi = st.session_state.get(pick_key)
                if hi is None or not 0 <= hi < len(hist):
                    hi = next((i for i, h in enumerate(hist) if h["업체"]), 0)

                def gray(row):   # 고른 줄은 노란색, 유찰 등 업체가 없는 줄은 흐리게
                    if row.name == hi:
                        return [f"background-color: {SEL_COLOR}; color: #2b2350; font-weight: bold"] * len(row)
                    return ["color: #9e9e9e" if row["결과"] != "개찰완료" else ""] * len(row)

                st.dataframe(hdf.style.apply(gray, axis=1), hide_index=True, width="stretch",
                                   height=min(420, 42 + 36 * len(hdf)),
                                   on_select="rerun", selection_mode="single-cell", key=hkey,
                                   column_config={"개찰일": st.column_config.TextColumn(width=85),
                                                  "1순위 업체": st.column_config.TextColumn(width=150),
                                                  "공고명": st.column_config.LinkColumn(
                                                      "공고명", display_text=r"#(.+)$", width="medium",
                                                      help="누르면 나라장터 입찰공고 상세가 새 탭으로 열립니다"),
                                                  "결과": st.column_config.TextColumn(width=70),
                                                  "투찰률": st.column_config.TextColumn(
                                                      width=95, help="예정가격 대비 투찰률. 협상 건처럼 나라장터에 없으면 배정예산 대비로 계산"),
                                                  "참가": st.column_config.TextColumn(width=45, help="참가 업체 수"),
                                                  "투찰금액": st.column_config.TextColumn(width=110)})
                st.caption("줄을 누르면 그 공고의 투찰 업체 전체가 아래에 나옵니다. (처음에는 가장 최근 개찰완료 공고 · 공고명을 누르면 나라장터 상세)")

                # ---- 고른 공고의 투찰 업체 전체 (개찰결과 상세)
                cur = hist[hi]
                if not cur["업체"]:
                    st.info(f"{cur['개찰일']} · {cur['결과']} — 투찰 업체 정보가 없습니다.")
                if cur and cur["업체"]:
                    st.markdown(f"**투찰 업체 {len(cur['업체'])}곳** · {cur['개찰일']} · {cur['공고명']}"
                                + (f" · {cur['낙찰방법']}" if cur["낙찰방법"] else "")
                                + (f" · 배정예산 {cur['배정예산']:,}원" if cur["배정예산"] else ""))
                    fdf = pd.DataFrame([{"순위": f["순위"], "업체명": f["업체명"], "투찰금액": f"{f['투찰금액']:,}" if f["투찰금액"] else "",
                                         "투찰률": f["투찰률"], "비고": f["비고"], "대표자": f["대표자"],
                                         "사업자등록번호": biz_no(f["사업자등록번호"]), "투찰일시": f["투찰일시"]}
                                        for f in cur["업체"]])
                    # 업체 줄의 아무 칸이나 누르면 그 업체 정보를 아래에 보여 줌 (처음에는 1순위)
                    fkey = f"bidders_{k}_{cur['공고번호']}"
                    fcells = ((st.session_state.get(fkey) or {}).get("selection") or {}).get("cells") or []
                    fi = next((c["row"] if isinstance(c, dict) else c[0] for c in fcells), 0)
                    fi = fi if 0 <= fi < len(cur["업체"]) else 0

                    def bidder_style(r):
                        if r.name == fi:
                            return [f"font-weight: bold; background-color: {SEL_COLOR}; color: #2b2350"] * len(r)
                        return ["font-weight: bold; background-color: #f3f4f6" if r["순위"] == 1 else ""] * len(r)

                    st.dataframe(fdf.style.apply(bidder_style, axis=1),
                                 hide_index=True, width="stretch", height=min(360, 42 + 36 * len(fdf)),
                                 on_select="rerun", selection_mode="single-cell", key=fkey,
                                 column_config={"순위": st.column_config.TextColumn(width=45),
                                                "업체명": st.column_config.TextColumn(width=150),
                                                "투찰률": st.column_config.TextColumn(width=125),
                                                "비고": st.column_config.TextColumn(width=60),
                                                "투찰금액": st.column_config.TextColumn(width=110)})
                    st.caption("업체 줄을 누르면 그 업체 정보가 아래에 나옵니다. (처음에는 1순위)")

                    # ---- 고른 업체 정보 (처음에는 1순위)
                    top = cur["업체"][fi]
                    mine = [h for h in hist if any(f["사업자등록번호"] == top["사업자등록번호"] for f in h["업체"])]
                    won = [h for h in mine if h["업체"][0]["사업자등록번호"] == top["사업자등록번호"]]
                    with st.container(border=True):
                        st.markdown(f"**{top['순위'] or '-'}순위 업체 정보 · {top['업체명']}**")
                        c1, c2 = st.columns(2)
                        c1.markdown(f"대표자: {top['대표자'] or '-'}  \n사업자등록번호: {biz_no(top['사업자등록번호'])}")
                        c2.markdown(f"최근 {gc.HISTORY_YEARS}년 이 사업 투찰 **{len(mine)}회** · 1순위 **{len(won)}회**  \n"
                                    f"이번 투찰: {top['투찰금액']:,}원 ({top['투찰률'] or '-'})" if top["투찰금액"]
                                    else f"최근 {gc.HISTORY_YEARS}년 이 사업 투찰 **{len(mine)}회** · 1순위 **{len(won)}회**")
                        # 규모(매출·인원)는 나라장터에 없어서, 기업정보 사이트 검색으로 바로 가는 링크를 붙임 (새 탭)
                        name = top["업체명"]
                        bare = re.sub(r"\(주\)|㈜|\(유\)|주식회사|유한회사|\s+", " ", name).strip()
                        q = quote_plus(f"{name} {top['대표자'] or ''} 기업정보".strip())
                        st.markdown(
                            "**규모(매출·인원) 보기** · "
                            f"[구글](https://www.google.com/search?q={q}) · "
                            f"[사람인](https://www.saramin.co.kr/zf_user/search/company?searchword={quote_plus(bare)}) · "
                            f"[잡코리아](https://www.jobkorea.co.kr/Search/?stext={quote_plus(bare)}&tabType=corp)",
                            help="매출·인원 같은 규모 정보는 로그인 없이 볼 수 있는 나라장터 화면에 없어서, "
                                 "업체명으로 기업정보 사이트를 검색하는 링크를 보여 줍니다. 누르면 새 탭으로 열립니다.")
out = pd.DataFrame([{c: r.get(c, "") for c in COLUMNS if c != "No"} | {"공고명(사업명)": r["제목"]}
                    | {"나라장터 상세": r.get("상세링크", "")} for r in rows])
st.download_button("CSV 내려받기", out.to_csv(index=False).encode("utf-8-sig"),
                   file_name=f"나라장터_입찰_사전규격_{kst_now():%Y%m%d}.csv", mime="text/csv")