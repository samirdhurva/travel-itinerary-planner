"""Travel Itinerary Planner — a Streamlit app.

Create and switch between multiple trips, add day-by-day activities, import
activities from CSV, visualize budgets, filter a sortable table, and generate
an optional AI highlight write-up.

Run with:   streamlit run app.py
AI summary: export ANTHROPIC_API_KEY=sk-...   (optional)
"""

from __future__ import annotations

import io
import json
import os
import uuid
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timedelta

import pandas as pd
import plotly.express as px
import streamlit as st
from dateutil import parser as date_parser

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TRIPS_FILE = "trips.json"

CATEGORIES = ["Sightseeing", "Food", "Transport", "Lodging", "Shopping", "Other"]

# Stable color per category, reused across every chart and the badges.
CATEGORY_COLORS = {
    "Sightseeing": "#4C9AFF",
    "Food": "#FF8B6B",
    "Transport": "#36B37E",
    "Lodging": "#9F7AEA",
    "Shopping": "#F6C445",
    "Other": "#8993A4",
}

CSV_COLUMNS = ["name", "day", "time", "category", "location", "cost", "notes"]

# Model used for the optional AI summary. Swap for any current Claude model id.
AI_MODEL = "claude-sonnet-4-6"


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class Activity:
    name: str
    day: int
    time: str = "09:00"
    category: str = "Other"
    location: str = ""
    cost: float = 0.0
    notes: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


@dataclass
class Trip:
    name: str
    destination: str = ""
    start_date: str = ""  # ISO date string, may be empty
    end_date: str = ""
    notes: str = ""
    activities: list[Activity] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


# --- serialization ---------------------------------------------------------


def trip_to_dict(trip: Trip) -> dict:
    data = asdict(trip)
    return data


def trip_from_dict(data: dict) -> Trip:
    activities = [Activity(**a) for a in data.get("activities", [])]
    return Trip(
        id=data.get("id", uuid.uuid4().hex),
        name=data.get("name", "Untitled Trip"),
        destination=data.get("destination", ""),
        start_date=data.get("start_date", ""),
        end_date=data.get("end_date", ""),
        notes=data.get("notes", ""),
        activities=activities,
    )


def save_trips() -> None:
    """Persist all trips to trips.json. Called after every mutation."""
    try:
        payload = [trip_to_dict(t) for t in st.session_state.trips]
        with open(TRIPS_FILE, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
    except OSError as exc:
        # Persistence is best-effort; surface but don't crash the session.
        st.warning(f"Could not save trips to disk: {exc}")


def load_trips() -> list[Trip]:
    if not os.path.exists(TRIPS_FILE):
        return []
    try:
        with open(TRIPS_FILE, "r", encoding="utf-8") as fh:
            return [trip_from_dict(d) for d in json.load(fh)]
    except (OSError, json.JSONDecodeError):
        return []


# --- helpers ---------------------------------------------------------------


def active_trip() -> Trip | None:
    tid = st.session_state.get("active_trip_id")
    return next((t for t in st.session_state.trips if t.id == tid), None)


def trip_dataframe(trip: Trip) -> pd.DataFrame:
    """Flatten a trip's activities into a DataFrame for tables/charts."""
    if not trip or not trip.activities:
        return pd.DataFrame(columns=["id"] + CSV_COLUMNS)
    rows = [asdict(a) for a in trip.activities]
    df = pd.DataFrame(rows)
    return df[["id"] + CSV_COLUMNS]


def day_to_date_label(trip: Trip, day: int) -> str:
    """Return e.g. 'Day 2 — Tue Jun 3' if the trip has a start date."""
    base = parse_date(trip.start_date)
    if base is None:
        return f"Day {day}"
    actual = base + timedelta(days=max(day - 1, 0))
    return f"Day {day} — {actual.strftime('%a %b %-d')}"


def parse_date(value: str) -> date | None:
    if not value:
        return None
    try:
        return date_parser.parse(value).date()
    except (ValueError, OverflowError):
        return None


def total_budget(trip: Trip) -> float:
    return sum(a.cost for a in trip.activities)


def total_days(trip: Trip) -> int:
    if trip.activities:
        return max(a.day for a in trip.activities)
    span = date_span(trip)
    return span if span else 0


def date_span(trip: Trip) -> int:
    start, end = parse_date(trip.start_date), parse_date(trip.end_date)
    if start and end and end >= start:
        return (end - start).days + 1
    return 0


# ---------------------------------------------------------------------------
# Session state init
# ---------------------------------------------------------------------------


def init_state() -> None:
    if "trips" not in st.session_state:
        st.session_state.trips = load_trips()
    if "active_trip_id" not in st.session_state:
        st.session_state.active_trip_id = (
            st.session_state.trips[0].id if st.session_state.trips else None
        )
    st.session_state.setdefault("show_new_trip_form", False)
    st.session_state.setdefault("confirm_delete", False)
    st.session_state.setdefault("editing_activity_id", None)
    st.session_state.setdefault("ai_summary_text", "")


# ---------------------------------------------------------------------------
# CSV handling
# ---------------------------------------------------------------------------


def parse_activities_csv(raw: pd.DataFrame) -> tuple[list[Activity], list[str]]:
    """Validate a DataFrame of activities. Returns (valid_activities, errors)."""
    valid: list[Activity] = []
    errors: list[str] = []

    missing = [c for c in ["name", "day"] if c not in raw.columns]
    if missing:
        errors.append(f"CSV is missing required column(s): {', '.join(missing)}")
        return valid, errors

    for idx, row in raw.iterrows():
        line = idx + 2  # account for header row + 0-index
        name = str(row.get("name", "")).strip()
        if not name or name.lower() == "nan":
            errors.append(f"Row {line}: missing activity name — skipped")
            continue
        try:
            day = int(float(row.get("day")))
            if day < 1:
                raise ValueError
        except (ValueError, TypeError):
            errors.append(f"Row {line}: invalid day '{row.get('day')}' — skipped")
            continue

        category = str(row.get("category", "Other")).strip().title()
        if category not in CATEGORIES:
            category = "Other"

        try:
            cost = float(row.get("cost", 0) or 0)
        except (ValueError, TypeError):
            cost = 0.0

        valid.append(
            Activity(
                name=name,
                day=day,
                time=clean_time(row.get("time", "09:00")),
                category=category,
                location=clean_str(row.get("location")),
                cost=cost,
                notes=clean_str(row.get("notes")),
            )
        )
    return valid, errors


def clean_str(value) -> str:
    s = str(value).strip()
    return "" if s.lower() == "nan" else s


def clean_time(value) -> str:
    s = str(value).strip()
    if s.lower() == "nan" or not s:
        return "09:00"
    try:
        return date_parser.parse(s).strftime("%H:%M")
    except (ValueError, OverflowError):
        return "09:00"


def activities_to_csv(trip: Trip) -> str:
    df = trip_dataframe(trip).drop(columns=["id"])
    return df.to_csv(index=False)


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------


def chart_budget_by_category(df: pd.DataFrame):
    grouped = df.groupby("category", as_index=False)["cost"].sum()
    grouped = grouped[grouped["cost"] > 0]
    fig = px.pie(
        grouped,
        names="category",
        values="cost",
        title="Budget breakdown by category",
        color="category",
        color_discrete_map=CATEGORY_COLORS,
        hole=0.4,
    )
    fig.update_traces(textposition="inside", textinfo="percent+label")
    return fig


def chart_cost_per_day(df: pd.DataFrame):
    grouped = df.groupby("day", as_index=False)["cost"].sum().sort_values("day")
    fig = px.bar(
        grouped,
        x="day",
        y="cost",
        title="Cost per day",
        labels={"day": "Day", "cost": "Cost"},
    )
    fig.update_traces(marker_color="#4C9AFF")
    fig.update_xaxes(dtick=1)
    return fig


def chart_activities_per_day(df: pd.DataFrame):
    grouped = df.groupby("day", as_index=False).size().sort_values("day")
    fig = px.bar(
        grouped,
        x="day",
        y="size",
        title="Activities per day",
        labels={"day": "Day", "size": "Activities"},
    )
    fig.update_traces(marker_color="#36B37E")
    fig.update_xaxes(dtick=1)
    return fig


def chart_timeline(trip: Trip, df: pd.DataFrame):
    """Gantt-style timeline; each activity is a 1-hour block on its day."""
    base = parse_date(trip.start_date) or date(2025, 1, 1)
    rows = []
    for _, r in df.iterrows():
        start_dt = datetime.combine(
            base + timedelta(days=int(r["day"]) - 1),
            datetime.strptime(clean_time(r["time"]), "%H:%M").time(),
        )
        rows.append(
            {
                "Activity": r["name"],
                "Start": start_dt,
                "Finish": start_dt + timedelta(hours=1),
                "category": r["category"],
                "Day": f"Day {int(r['day'])}",
            }
        )
    tdf = pd.DataFrame(rows)
    fig = px.timeline(
        tdf,
        x_start="Start",
        x_end="Finish",
        y="Activity",
        color="category",
        color_discrete_map=CATEGORY_COLORS,
        title="Trip timeline",
        hover_data=["Day"],
    )
    fig.update_yaxes(autorange="reversed")
    return fig


# ---------------------------------------------------------------------------
# AI summary
# ---------------------------------------------------------------------------


def get_api_key() -> str | None:
    # st.secrets raises if no secrets file exists, so guard it.
    try:
        if "ANTHROPIC_API_KEY" in st.secrets:
            return st.secrets["ANTHROPIC_API_KEY"]
    except Exception:
        pass
    return os.environ.get("ANTHROPIC_API_KEY")


def stream_ai_summary(trip: Trip):
    """Yield text chunks of an AI-generated trip highlight write-up."""
    from anthropic import Anthropic

    client = Anthropic(api_key=get_api_key())

    df = trip_dataframe(trip)
    activity_lines = "\n".join(
        f"- Day {r.day} {r.time} [{r.category}] {r.name}"
        f" @ {r.location or 'n/a'} (${r.cost:.0f})"
        for r in df.itertuples(index=False)
    )
    prompt = (
        f"Write a friendly 3-4 paragraph travel highlight write-up for this trip.\n"
        f"Use emoji section headers. Be warm and specific, mention standout "
        f"activities, food, and rough budget feel — but keep it concise.\n\n"
        f"Trip: {trip.name}\n"
        f"Destination: {trip.destination or 'n/a'}\n"
        f"Dates: {trip.start_date or '?'} to {trip.end_date or '?'}\n"
        f"Notes: {trip.notes or 'none'}\n\n"
        f"Activities:\n{activity_lines}\n"
    )

    with client.messages.stream(
        model=AI_MODEL,
        max_tokens=1000,
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        for text in stream.text_stream:
            yield text


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------


def render_sidebar() -> None:
    st.sidebar.title("🌍 My Trips")

    if not st.session_state.trips:
        st.sidebar.caption("No trips yet — create one below.")

    for trip in st.session_state.trips:
        is_active = trip.id == st.session_state.active_trip_id
        label = f"{'✈️ ' if is_active else ''}{trip.name}"
        if st.sidebar.button(
            label,
            key=f"select_{trip.id}",
            use_container_width=True,
            type="primary" if is_active else "secondary",
        ):
            st.session_state.active_trip_id = trip.id
            st.session_state.editing_activity_id = None
            st.session_state.confirm_delete = False
            st.rerun()

    st.sidebar.divider()

    if st.sidebar.button("➕ New Trip", use_container_width=True):
        st.session_state.show_new_trip_form = not st.session_state.show_new_trip_form

    if st.session_state.show_new_trip_form:
        render_new_trip_form()

    # Delete active trip (with confirmation)
    trip = active_trip()
    if trip:
        st.sidebar.divider()
        if not st.session_state.confirm_delete:
            if st.sidebar.button("🗑️ Delete this trip", use_container_width=True):
                st.session_state.confirm_delete = True
                st.rerun()
        else:
            st.sidebar.warning(f"Delete **{trip.name}**?")
            c1, c2 = st.sidebar.columns(2)
            if c1.button("Yes, delete", use_container_width=True, type="primary"):
                st.session_state.trips = [
                    t for t in st.session_state.trips if t.id != trip.id
                ]
                st.session_state.active_trip_id = (
                    st.session_state.trips[0].id if st.session_state.trips else None
                )
                st.session_state.confirm_delete = False
                save_trips()
                st.rerun()
            if c2.button("Cancel", use_container_width=True):
                st.session_state.confirm_delete = False
                st.rerun()


def render_new_trip_form() -> None:
    with st.sidebar.form("new_trip_form", clear_on_submit=True):
        st.subheader("New Trip")
        name = st.text_input("Trip name", placeholder="Tokyo Adventure")
        destination = st.text_input("Destination", placeholder="Tokyo, Japan")
        col1, col2 = st.columns(2)
        start = col1.date_input("Start date", value=None)
        end = col2.date_input("End date", value=None)
        notes = st.text_area("Notes", placeholder="Any planning notes…")
        submitted = st.form_submit_button("Create trip", use_container_width=True)

        if submitted:
            if not name.strip():
                st.error("Please give the trip a name.")
                return
            trip = Trip(
                name=name.strip(),
                destination=destination.strip(),
                start_date=start.isoformat() if start else "",
                end_date=end.isoformat() if end else "",
                notes=notes.strip(),
            )
            st.session_state.trips.append(trip)
            st.session_state.active_trip_id = trip.id
            st.session_state.show_new_trip_form = False
            save_trips()
            st.rerun()


# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------


def render_summary_stats(trip: Trip) -> None:
    c1, c2, c3 = st.columns(3)
    c1.metric("Total Days", total_days(trip))
    c2.metric("Total Activities", len(trip.activities))
    c3.metric("Total Budget", f"${total_budget(trip):,.2f}")


def render_itinerary_tab(trip: Trip) -> None:
    render_summary_stats(trip)
    st.divider()

    if not trip.activities:
        st.info("No activities yet. Add some in the ➕ Add Activity tab or import a CSV.")
        return

    days = sorted({a.day for a in trip.activities})
    for day in days:
        day_acts = sorted(
            [a for a in trip.activities if a.day == day], key=lambda a: a.time
        )
        with st.expander(day_to_date_label(trip, day), expanded=(day == days[0])):
            for act in day_acts:
                render_activity_card(act)


def render_activity_card(act: Activity) -> None:
    color = CATEGORY_COLORS.get(act.category, "#8993A4")
    cost_str = f"${act.cost:,.2f}" if act.cost else "Free"
    location = f"📍 {act.location}" if act.location else ""
    notes = f"<div style='color:#6B778C;margin-top:6px;'>{act.notes}</div>" if act.notes else ""
    badge = (
        f"<span style='background:{color};color:white;padding:2px 10px;"
        f"border-radius:12px;font-size:0.75rem;font-weight:600;'>{act.category}</span>"
    )
    st.markdown(
        f"""
        <div style="border:1px solid #E2E5E9;border-left:5px solid {color};
                    border-radius:8px;padding:12px 16px;margin-bottom:10px;
                    background:#FFFFFF;">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <div style="font-weight:600;font-size:1.02rem;">🕑 {act.time} &nbsp; {act.name}</div>
            <div>{badge}</div>
          </div>
          <div style="color:#42526E;margin-top:4px;">{location} &nbsp;&nbsp; 💰 {cost_str}</div>
          {notes}
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_add_activity_tab(trip: Trip) -> None:
    editing = next(
        (a for a in trip.activities if a.id == st.session_state.editing_activity_id),
        None,
    )
    st.subheader("✏️ Edit Activity" if editing else "➕ Add Activity")

    with st.form("activity_form", clear_on_submit=not editing):
        col1, col2 = st.columns(2)
        name = col1.text_input("Name", value=editing.name if editing else "")
        day = col2.number_input(
            "Day", min_value=1, step=1, value=editing.day if editing else 1
        )
        col3, col4 = st.columns(2)
        time_default = (
            datetime.strptime(editing.time, "%H:%M").time()
            if editing
            else datetime.strptime("09:00", "%H:%M").time()
        )
        time_val = col3.time_input("Time", value=time_default)
        category = col4.selectbox(
            "Category",
            CATEGORIES,
            index=CATEGORIES.index(editing.category) if editing else 0,
        )
        col5, col6 = st.columns(2)
        location = col5.text_input("Location", value=editing.location if editing else "")
        cost = col6.number_input(
            "Cost", min_value=0.0, step=5.0, value=editing.cost if editing else 0.0
        )
        notes = st.text_area("Notes", value=editing.notes if editing else "")

        submit_label = "Save changes" if editing else "Add activity"
        c1, c2 = st.columns([1, 1])
        submitted = c1.form_submit_button(submit_label, use_container_width=True, type="primary")
        cancelled = c2.form_submit_button(
            "Cancel edit", use_container_width=True, disabled=not editing
        )

    if cancelled:
        st.session_state.editing_activity_id = None
        st.rerun()

    if submitted:
        if not name.strip():
            st.error("Activity needs a name.")
        else:
            if editing:
                editing.name = name.strip()
                editing.day = int(day)
                editing.time = time_val.strftime("%H:%M")
                editing.category = category
                editing.location = location.strip()
                editing.cost = float(cost)
                editing.notes = notes.strip()
                st.session_state.editing_activity_id = None
                st.success("Activity updated ✅")
            else:
                trip.activities.append(
                    Activity(
                        name=name.strip(),
                        day=int(day),
                        time=time_val.strftime("%H:%M"),
                        category=category,
                        location=location.strip(),
                        cost=float(cost),
                        notes=notes.strip(),
                    )
                )
                st.success(f"Added “{name.strip()}” to Day {int(day)} ✅")
            save_trips()
            st.rerun()

    # --- list with edit / delete ------------------------------------------
    if trip.activities:
        st.divider()
        st.caption("All activities — edit or delete below.")
        for act in sorted(trip.activities, key=lambda a: (a.day, a.time)):
            cols = st.columns([5, 1, 1])
            cols[0].write(
                f"**Day {act.day} · {act.time}** — {act.name}  "
                f"({act.category}, ${act.cost:,.2f})"
            )
            if cols[1].button("Edit", key=f"edit_{act.id}", use_container_width=True):
                st.session_state.editing_activity_id = act.id
                st.rerun()
            if cols[2].button("Delete", key=f"del_{act.id}", use_container_width=True):
                trip.activities = [a for a in trip.activities if a.id != act.id]
                if st.session_state.editing_activity_id == act.id:
                    st.session_state.editing_activity_id = None
                save_trips()
                st.rerun()


def render_charts_tab(trip: Trip) -> None:
    df = trip_dataframe(trip)
    if df.empty:
        st.info("Add activities to see charts.")
        return

    c1, c2 = st.columns(2)
    with c1:
        st.plotly_chart(chart_budget_by_category(df), use_container_width=True)
    with c2:
        st.plotly_chart(chart_cost_per_day(df), use_container_width=True)

    st.plotly_chart(chart_activities_per_day(df), use_container_width=True)
    st.plotly_chart(chart_timeline(trip, df), use_container_width=True)


def render_table_tab(trip: Trip) -> None:
    df = trip_dataframe(trip).drop(columns=["id"])
    if df.empty:
        st.info("No activities to show.")
        return

    days = sorted(df["day"].unique().tolist())
    cats = sorted(df["category"].unique().tolist())
    max_cost = float(df["cost"].max())

    c1, c2, c3 = st.columns(3)
    sel_days = c1.multiselect("Day", days, default=days)
    sel_cats = c2.multiselect("Category", cats, default=cats)
    cost_cap = c3.slider(
        "Max cost",
        min_value=0.0,
        max_value=max_cost if max_cost > 0 else 1.0,
        value=max_cost if max_cost > 0 else 1.0,
    )

    filtered = df[
        df["day"].isin(sel_days)
        & df["category"].isin(sel_cats)
        & (df["cost"] <= cost_cap)
    ].sort_values(["day", "time"])

    st.dataframe(filtered, use_container_width=True, hide_index=True)
    st.caption(
        f"Showing {len(filtered)} of {len(df)} activities · "
        f"filtered budget ${filtered['cost'].sum():,.2f}"
    )

    st.download_button(
        "⬇️ Export filtered view to CSV",
        data=filtered.to_csv(index=False),
        file_name=f"{trip.name.replace(' ', '_')}_filtered.csv",
        mime="text/csv",
    )


def render_import_tab(trip: Trip) -> None:
    st.write("Upload a CSV with columns: " + ", ".join(f"`{c}`" for c in CSV_COLUMNS))

    sample_path = os.path.join("sample_data", "tokyo_trip.csv")
    if os.path.exists(sample_path):
        with open(sample_path, "r", encoding="utf-8") as fh:
            st.download_button(
                "⬇️ Download Sample CSV",
                data=fh.read(),
                file_name="sample_activities.csv",
                mime="text/csv",
            )

    uploaded = st.file_uploader("Drag and drop a CSV", type=["csv"])
    if not uploaded:
        return

    try:
        raw = pd.read_csv(uploaded)
    except Exception as exc:  # noqa: BLE001 - surface any parse failure
        st.error(f"Could not read CSV: {exc}")
        return

    valid, errors = parse_activities_csv(raw)

    for err in errors:
        st.warning(err)

    if not valid:
        st.error("No valid rows to import.")
        return

    st.success(f"{len(valid)} valid row(s) ready to import.")
    preview = pd.DataFrame([asdict(a) for a in valid])[CSV_COLUMNS]
    st.dataframe(preview, use_container_width=True, hide_index=True)

    if st.button("✅ Confirm Import", type="primary"):
        trip.activities.extend(valid)
        save_trips()
        st.success(f"Imported {len(valid)} activities into “{trip.name}”.")
        st.rerun()


def render_ai_tab(trip: Trip) -> None:
    st.subheader("🤖 AI Trip Summary")

    if not trip.activities:
        st.info("Add activities first, then generate a summary.")
        return

    if not get_api_key():
        st.warning(
            "No API key found. Set `ANTHROPIC_API_KEY` as an environment variable "
            "or in `.streamlit/secrets.toml` to enable AI summaries."
        )
        return

    if st.button("✨ Generate Trip Summary", type="primary"):
        try:
            st.session_state.ai_summary_text = st.write_stream(stream_ai_summary(trip))
        except Exception as exc:  # noqa: BLE001 - show API errors to the user
            st.error(f"AI request failed: {exc}")
            return

    if st.session_state.ai_summary_text:
        st.divider()
        st.download_button(
            "⬇️ Download summary as .txt",
            data=st.session_state.ai_summary_text,
            file_name=f"{trip.name.replace(' ', '_')}_summary.txt",
            mime="text/plain",
        )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Travel Itinerary Planner", page_icon="🌍", layout="wide")
    init_state()
    render_sidebar()

    trip = active_trip()
    if trip is None:
        st.title("🌍 Travel Itinerary Planner")
        st.info("← Create your first trip from the sidebar to get started.")
        return

    st.title(f"🌍 {trip.name}")
    subtitle = " · ".join(
        x for x in [trip.destination, f"{trip.start_date} → {trip.end_date}".strip(" →")]
        if x and x.strip()
    )
    if subtitle:
        st.caption(subtitle)
    if trip.notes:
        st.caption(f"📝 {trip.notes}")

    tabs = st.tabs(
        ["📅 Itinerary", "➕ Add Activity", "📊 Charts", "📋 Table", "📥 Import CSV", "🤖 AI Summary"]
    )
    with tabs[0]:
        render_itinerary_tab(trip)
    with tabs[1]:
        render_add_activity_tab(trip)
    with tabs[2]:
        render_charts_tab(trip)
    with tabs[3]:
        render_table_tab(trip)
    with tabs[4]:
        render_import_tab(trip)
    with tabs[5]:
        render_ai_tab(trip)


if __name__ == "__main__":
    main()
