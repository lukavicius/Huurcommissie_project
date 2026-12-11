"""Web chat UI:  streamlit run app.py"""
from __future__ import annotations

import streamlit as st

from huurrag.pipeline import RentalLawAssistant
from huurrag.privacy import new_session_id, purge_old_logs
from huurrag.prompts import DISCLAIMER
from huurrag.render import to_markdown
from huurrag.sources import check_freshness

st.set_page_config(page_title="Huurrecht-assistent", page_icon="🏠", layout="centered")


@st.cache_resource
def assistant() -> RentalLawAssistant:
    purge_old_logs()
    return RentalLawAssistant()


if "sid" not in st.session_state:
    st.session_state.sid = new_session_id()
    st.session_state.history = []      # [{"role", "content"}] plain text for the model
    st.session_state.rendered = []     # [{"role", "md"}] what the user sees

with st.sidebar:
    st.header("Huurrecht-assistent")
    role_label = st.radio("Ik ben / I am", ["Huurder / Tenant", "Verhuurder / Landlord", "Zeg ik liever niet / Prefer not to say"])
    role = {"Huurder / Tenant": "tenant", "Verhuurder / Landlord": "landlord"}.get(role_label)
    fresh = check_freshness()
    st.caption(fresh.note)
    for w in fresh.warnings:
        st.warning(w)
    st.info(DISCLAIMER["nl"] + "\n\n" + DISCLAIMER["en"])
    st.caption("Deel geen namen, adressen of andere persoonsgegevens. Vragen worden zonder "
               "persoonsgegevens maximaal 30 dagen bewaard om de kwaliteit te verbeteren. / "
               "Please don't share names, addresses or other personal data. Questions are "
               "stored with personal data removed for at most 30 days to improve quality.")
    if st.button("Nieuw gesprek / New chat"):
        st.session_state.clear()
        st.rerun()

for m in st.session_state.rendered:
    with st.chat_message(m["role"]):
        st.markdown(m["md"])

if q := st.chat_input("Stel je vraag over huren / Ask your rental question"):
    with st.chat_message("user"):
        st.markdown(q)
    with st.chat_message("assistant"):
        with st.spinner("Wetteksten doorzoeken... / Searching the law..."):
            ans = assistant().ask(q, st.session_state.history, role=role,
                                  session_id=st.session_state.sid)
        md = to_markdown(ans)
        st.markdown(md)
    st.session_state.rendered += [{"role": "user", "md": q}, {"role": "assistant", "md": md}]
    st.session_state.history += [{"role": "user", "content": q},
                                 {"role": "assistant", "content": ans.text}]
