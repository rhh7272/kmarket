"""나라장터 입찰공고 조회 화면 (Streamlit).

실행:  streamlit run app.py
"""
import datetime as dt
import logging

import pandas as pd
import streamlit as st

import g2b_collector as gc

# 나라장터 입찰공고목록과 같은 열 순서
BID_COLUMNS = ["No", "업무구분", "업무여부", "낙찰세부구분", "구분", "입찰공고번호", "공고명", "공고기관", "수요기관",
               "게시일시(입찰마감일시)", "단계", "세부절차", "세부절차상태", "모의점검", "입찰진행", "요약"]
NEW_BG = "background-color: #fff6cc"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
st.set_page_config(page_title="나라장터 입찰공고 조회", page_icon="📋", layout="wide")
cfg = gc.load_config()


def months_ago(d, months):
    y, m = d.year, d.month - months
    while m <= 0:
        m += 12
        y -= 1
    return d.replace(year=y, month=m, day=min(d.day, 28))


def split_list(text):
    return [t.strip() for t in text.replace("\n", ",").split(",") if t.strip()]


def set_period(months):
    today = dt.date.today()
    st.session_state.period = (months_ago(today, months), today)


def reset_conditions():
    st.session_state.keywords = ", ".join(cfg["keywords"])
    st.session_state.agencies = ", ".join(cfg["agencies"])
    set_period(cfg.get("search_months", 3))


# ---------------------------------------------------------------- 상태 초기화
if "keywords" not in st.session_state:
    reset_conditions()
st.session_state.setdefault("result", None)        # 마지막 조회 결과
st.session_state.setdefault("partial", [])         # 조회 도중까지 모은 결과 (중지 시 표시)
st.session_state.setdefault("searching", False)

# ---------------------------------------------------------------- 검색 조건
st.caption("입찰 > 입찰공고 > 입찰공고목록")
st.title("입찰공고목록")

with st.container(border=True):
    c1, c2 = st.columns(2)
    c1.text_input("공고명 검색어", key="keywords", help="쉼표(,)로 구분 · 하나라도 공고명에 포함되면 조회")
    c2.text_input("수요기관", key="agencies", help="쉼표(,)로 구분 · 수요기관 또는 공고기관 이름에 포함되면 조회")
    c3, c4, c5, c6 = st.columns([3, 1, 1, 1], vertical_alignment="bottom")
    c3.date_input("게시일자", key="period", format="YYYY-MM-DD")
    c4.button("1개월", on_click=set_period, args=(1,), use_container_width=True)
    c5.button("3개월", on_click=set_period, args=(3,), use_container_width=True)
    c6.button("6개월", on_click=set_period, args=(6,), use_container_width=True)

    b1, b2, b3, _ = st.columns([1, 1, 1, 5])
    search_clicked = b1.button("조회", type="primary", use_container_width=True)
    stop_clicked = b2.button("중지", use_container_width=True)
    b3.button("초기화", on_click=reset_conditions, use_container_width=True)

# ---------------------------------------------------------------- 중지
# 조회 중에 [중지]를 누르면 Streamlit 이 진행 중인 조회를 끊고 화면을 다시 그립니다.
# 그때까지 모은 결과(partial)만 보여 주고 조회 이력은 저장하지 않습니다.
if stop_clicked and st.session_state.searching:
    st.session_state.searching = False
    bids = st.session_state.partial
    gc.mark_and_save(bids, save=False)
    st.session_state.result = {"bids": bids, "cancelled": True,
                               "now": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                               "lastRun": gc.load_state().get("last_run")}

# ---------------------------------------------------------------- 조회
if search_clicked:
    keywords, agencies = split_list(st.session_state.keywords), split_list(st.session_state.agencies)
    period = st.session_state.period
    if not keywords or not agencies:
        st.warning("검색어와 수요기관을 입력해 주세요.")
    elif not isinstance(period, (tuple, list)) or len(period) != 2:
        st.warning("게시일자의 시작일과 종료일을 모두 선택해 주세요.")
    else:
        frm, to = period[0].strftime("%Y%m%d"), period[1].strftime("%Y%m%d")
        st.session_state.searching = True
        st.session_state.partial = []
        with st.status("조회 중입니다... (멈추려면 [중지])", expanded=True) as status:
            line = st.empty()

            def progress(msg, partial):
                st.session_state.partial = partial
                line.write(f"{msg} · 공고 {len(partial)}건 발견")  # 여기서 [중지] 입력이 반영됨

            bids = gc.fetch_g2b_bids(keywords, agencies, cfg.get("agency_aliases", {}), frm, to, progress)
            last_run, now = gc.mark_and_save(bids, save=True)
            status.update(label=f"조회 완료 · 입찰공고 {len(bids)}건", state="complete", expanded=False)
        st.session_state.searching = False
        st.session_state.result = {"bids": bids, "cancelled": False, "now": now, "lastRun": last_run}

# ---------------------------------------------------------------- 결과
res = st.session_state.result
if res is None:
    last = gc.load_state().get("last_run")
    st.info("검색 조건을 확인하고 [조회]를 눌러 주세요. "
            + (f"(이전 조회: {last})" if last else "(첫 조회는 모든 공고가 신규로 표시됩니다)"))
    st.stop()

if res["cancelled"]:
    st.warning("조회를 중지했습니다. 중지 전까지 찾은 공고만 표시합니다. (조회 이력은 저장하지 않음)")
else:
    st.caption((f"이전 조회: {res['lastRun']} · " if res["lastRun"] else "첫 조회 · ") + f"이번 조회: {res['now']}")

all_bids = res["bids"]
n_new = sum(r["신규"] for r in all_bids)
c1, c2 = st.columns([4, 1], vertical_alignment="center")
c1.markdown(f"총 **{len(all_bids)}**건 (신규 **{n_new}**건 / 기존 {len(all_bids) - n_new}건)")
new_only = c2.checkbox("신규만 보기")

rows = [r for r in all_bids if r["신규"] or not new_only]
if not rows:
    st.write("조회 결과가 없습니다.")
    st.stop()

df = pd.DataFrame([{
    "No": i, "업무구분": r["업무구분"], "업무여부": r["업무여부"], "낙찰세부구분": r["낙찰세부구분"],
    "구분": r["구분"], "입찰공고번호": r["입찰공고번호"],
    "공고명": ("[신규] " if r["신규"] else "") + r["공고명"],
    "공고기관": r["공고기관"], "수요기관": r["수요기관"],
    "게시일시(입찰마감일시)": f"{r['게시일시']} ({r['입찰마감일시'] or '-'})",
    "단계": r["단계"], "세부절차": r["세부절차"], "세부절차상태": r["세부절차상태"],
    "모의점검": r["모의점검"], "입찰진행": r["입찰진행"], "요약": "요약 ▸",
} for i, r in enumerate(rows, 1)], columns=BID_COLUMNS)
flags = [r["신규"] for r in rows]

event = st.dataframe(
    df.style.apply(lambda r: [NEW_BG if flags[r.name] else ""] * len(r), axis=1),
    hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row", key="bid_table",
    column_config={"No": st.column_config.NumberColumn(width="small"),
                   "공고명": st.column_config.TextColumn(width="large")})
st.caption("행을 선택하면 아래에 공고 요약이 나옵니다. 입찰공고번호로 나라장터에서 검색하세요. "
           "(모의점검·입찰진행은 나라장터 로그인이 필요한 기능이라 표시만 합니다)")

sel = event.selection.rows
if sel:
    r = rows[sel[0]]
    with st.container(border=True):
        st.markdown(f"**공고 요약 · {r['입찰공고번호']}**")
        st.text(r["요약"])
        if r["외부링크"]:
            st.link_button("외부 연계 공고 열기", r["외부링크"])

st.download_button("CSV 내려받기", df.drop(columns=["요약"]).to_csv(index=False).encode("utf-8-sig"),
                   file_name=f"입찰공고_{dt.date.today():%Y%m%d}.csv", mime="text/csv")
