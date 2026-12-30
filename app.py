import streamlit as st
import pandas as pd
import numpy as np
import hashlib
import plotly.express as px
import plotly.graph_objects as go
from sqlalchemy import create_engine, text
from datetime import timedelta, date
from fpdf import FPDF

# =========================
# 🌐 WEBSITE CONFIG & STYLE
# =========================
st.set_page_config(
    page_title="RetailPulse AI — Supply Chain Platform",
    page_icon="🛒",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
    .block-container { padding-top: 1.5rem; }
    [data-testid="stMetric"] {
        background-color: #f8f9fa;
        border: 1px solid #e9ecef;
        border-radius: 10px;
        padding: 15px;
    }
</style>
""", unsafe_allow_html=True)

# Connect to PostgreSQL (uses Streamlit Cloud Secrets when deployed, local DB otherwise)
try:
    DB_URL = st.secrets["DATABASE_URL"]
except Exception:
    DB_URL = "postgresql+psycopg2://postgres:gokul2008@localhost:5432/supply_chain"

engine = create_engine(DB_URL, pool_pre_ping=True)

# =========================
# 🔐 DATABASE INIT & AUTH
# =========================
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def init_users_table():
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS users (
                user_id SERIAL PRIMARY KEY,
                full_name VARCHAR(100) NOT NULL,
                email VARCHAR(150) UNIQUE NOT NULL,
                password_hash VARCHAR(256) NOT NULL,
                role VARCHAR(50) DEFAULT 'Store Manager',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """))

def init_finance_tables():
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS employees (
                emp_id SERIAL PRIMARY KEY,
                full_name VARCHAR(100) NOT NULL,
                role VARCHAR(60) NOT NULL,
                phone VARCHAR(20),
                monthly_salary NUMERIC(10, 2) NOT NULL,
                joined_date DATE DEFAULT CURRENT_DATE
            );
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS expenses (
                expense_id SERIAL PRIMARY KEY,
                expense_date DATE NOT NULL,
                category VARCHAR(60) NOT NULL,
                description VARCHAR(200),
                amount NUMERIC(10, 2) NOT NULL
            );
        """))

def create_user(full_name: str, email: str, password: str, role: str):
    try:
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO users (full_name, email, password_hash, role) VALUES (:n, :e, :p, :r);"),
                {"n": full_name.strip(), "e": email.strip().lower(), "p": hash_password(password), "r": role}
            )
        return True, "Account created successfully! Please sign in."
    except Exception:
        return False, "An account with this email already exists."

def authenticate_user(email: str, password: str):
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT full_name, email, role FROM users WHERE email = :e AND password_hash = :p;"),
            {"e": email.strip().lower(), "p": hash_password(password)}
        ).fetchone()
    return row

init_users_table()
init_finance_tables()

# Initialize login state
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
    st.session_state.user = None

# =========================
# 🔑 LOGIN / SIGN UP SCREEN
# =========================
if not st.session_state.logged_in:
    _, center, _ = st.columns([1, 1.4, 1])
    with center:
        st.title("🛒 RetailPulse AI")
        st.caption("Smart Supply Chain Demand Forecasting & Inventory Platform")
        st.divider()

        tab_login, tab_signup = st.tabs(["Sign In", "Create Account"])

        with tab_login:
            with st.form("login_form"):
                login_email = st.text_input("Email")
                login_pw = st.text_input("Password", type="password")
                login_btn = st.form_submit_button("Sign In", use_container_width=True)
                if login_btn:
                    if not login_email or not login_pw:
                        st.warning("Please enter both email and password.")
                    else:
                        user = authenticate_user(login_email, login_pw)
                        if user:
                            st.session_state.logged_in = True
                            st.session_state.user = {
                                "name": user[0],
                                "email": user[1],
                                "role": user[2]
                            }
                            st.rerun()
                        else:
                            st.error("Invalid email or password.")

        with tab_signup:
            with st.form("signup_form"):
                new_name = st.text_input("Full Name")
                new_email = st.text_input("Email Address")
                new_role = st.selectbox("Role", ["Store Manager", "Owner / Admin", "Inventory Analyst"])
                new_pw = st.text_input("Password", type="password")
                confirm_pw = st.text_input("Confirm Password", type="password")
                signup_btn = st.form_submit_button("Create Account", use_container_width=True)
                if signup_btn:
                    if not new_name or not new_email or not new_pw:
                        st.warning("Please fill in all fields.")
                    elif len(new_pw) < 6:
                        st.warning("Password must be at least 6 characters long.")
                    elif new_pw != confirm_pw:
                        st.error("Passwords do not match.")
                    else:
                        ok, msg = create_user(new_name, new_email, new_pw, new_role)
                        if ok:
                            st.success(msg)
                        else:
                            st.error(msg)

    st.stop()

# =========================
# DATA LOADER (After Login)
# =========================
def load_data():
    inv_query = """
    SELECT p.product_id, p.name AS product_name, p.category, p.unit,
           i.stock, i.reorder_level,
           CASE WHEN i.stock < i.reorder_level THEN 'REORDER NEEDED' ELSE 'OK' END AS status
    FROM inventory i
    JOIN product p ON i.product_id = p.product_id
    ORDER BY p.product_id;
    """
    inv_df = pd.read_sql(inv_query, engine)
    sales_df = pd.read_sql(
        "SELECT s.date, s.product_id, p.name AS product_name, s.quantity, s.selling_price "
        "FROM sales s JOIN product p ON s.product_id = p.product_id ORDER BY s.date;",
        engine
    )
    sales_df["date"] = pd.to_datetime(sales_df["date"])
    market_df = pd.read_sql(
        "SELECT m.signal_id, m.date, m.product_id, p.name AS product_name, m.market_price, m.source "
        "FROM market_signals m JOIN product p ON m.product_id = p.product_id ORDER BY m.date DESC;",
        engine
    )
    events_df = pd.read_sql("SELECT * FROM supply_events;", engine)
    return inv_df, sales_df, market_df, events_df

# =========================
# 📄 PDF REPORT GENERATOR
# =========================
def safe_text(value) -> str:
    """Keeps text PDF-safe (avoids errors with special symbols)."""
    return str(value).replace("₹", "Rs. ").encode("latin-1", "replace").decode("latin-1")

def generate_full_pdf_report(inv_df, sales_df, market_df, emp_df, exp_df) -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    # Title
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "RetailPulse AI - Complete Store Report", new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Generated on: {date.today().strftime('%d %B %Y')}", new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.ln(6)

    # 1. FINANCIAL SUMMARY
    total_income = float((sales_df["quantity"] * sales_df["selling_price"]).sum()) if not sales_df.empty else 0.0
    total_expenses = float(exp_df["amount"].sum()) if not exp_df.empty else 0.0
    total_salary = float(emp_df["monthly_salary"].sum()) if not emp_df.empty else 0.0
    net_profit = total_income - (total_expenses + total_salary)

    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "1. Financial Summary (Income vs Expenses)", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(95, 7, f"Total Income (Sales): Rs. {total_income:,.2f}", border=1)
    pdf.cell(95, 7, f"Store Expenses & Bills: Rs. {total_expenses:,.2f}", border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.cell(95, 7, f"Total Monthly Salaries: Rs. {total_salary:,.2f}", border=1)
    pdf.cell(95, 7, f"Net Profit: Rs. {net_profit:,.2f}", border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)

    # 2. EXPENSES & MAINTENANCE BILLS
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "2. Store Expenses & Maintenance Bills", new_x="LMARGIN", new_y="NEXT")
    if exp_df.empty:
        pdf.set_font("Helvetica", "I", 10)
        pdf.cell(0, 6, "No expenses recorded.", new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(28, 7, "Date", border=1)
        pdf.cell(45, 7, "Category", border=1)
        pdf.cell(82, 7, "Description", border=1)
        pdf.cell(35, 7, "Amount (Rs.)", border=1, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        for _, row in exp_df.iterrows():
            pdf.cell(28, 6, safe_text(row["expense_date"]), border=1)
            pdf.cell(45, 6, safe_text(row["category"])[:24], border=1)
            pdf.cell(82, 6, safe_text(row["description"])[:45], border=1)
            pdf.cell(35, 6, f"{float(row['amount']):,.2f}", border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)

    # 3. EMPLOYEES & SALARIES
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "3. Employees & Monthly Salaries", new_x="LMARGIN", new_y="NEXT")
    if emp_df.empty:
        pdf.set_font("Helvetica", "I", 10)
        pdf.cell(0, 6, "No employees recorded.", new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(15, 7, "ID", border=1)
        pdf.cell(55, 7, "Name", border=1)
        pdf.cell(45, 7, "Role", border=1)
        pdf.cell(40, 7, "Phone", border=1)
        pdf.cell(35, 7, "Salary (Rs.)", border=1, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        for _, row in emp_df.iterrows():
            pdf.cell(15, 6, safe_text(row["emp_id"]), border=1)
            pdf.cell(55, 6, safe_text(row["full_name"])[:28], border=1)
            pdf.cell(45, 6, safe_text(row["role"])[:22], border=1)
            pdf.cell(40, 6, safe_text(row["phone"])[:18], border=1)
            pdf.cell(35, 6, f"{float(row['monthly_salary']):,.2f}", border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)

    # 4. PRODUCT RATES & INVENTORY
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, f"4. Product Rates & Stock ({len(inv_df)} Products)", new_x="LMARGIN", new_y="NEXT")

    latest_mkt = (
        market_df.sort_values("date", ascending=False)
        .drop_duplicates(subset=["product_id"])[["product_id", "market_price"]]
    ) if not market_df.empty else pd.DataFrame(columns=["product_id", "market_price"])

    prod_report = inv_df.merge(latest_mkt, on="product_id", how="left")

    pdf.set_font("Helvetica", "B", 8)
    pdf.cell(14, 7, "ID", border=1)
    pdf.cell(76, 7, "Product Name", border=1)
    pdf.cell(42, 7, "Category", border=1)
    pdf.cell(22, 7, "Stock", border=1)
    pdf.cell(36, 7, "Rate (Rs.)", border=1, new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 8)
    for _, row in prod_report.iterrows():
        rate_str = f"{float(row['market_price']):,.2f}" if pd.notna(row["market_price"]) else "N/A"
        pdf.cell(14, 6, safe_text(row["product_id"]), border=1)
        pdf.cell(76, 6, safe_text(row["product_name"])[:42], border=1)
        pdf.cell(42, 6, safe_text(row["category"])[:22], border=1)
        pdf.cell(22, 6, f"{int(row['stock'])} {safe_text(row['unit'])[:4]}", border=1)
        pdf.cell(36, 6, rate_str, border=1, new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())

inv_df, sales_df, market_df, events_df = load_data()

# =========================
# 🧭 WEBSITE NAVIGATION
# =========================
st.sidebar.title("🛒 RetailPulse AI")
st.sidebar.caption("Smart Supply Chain Platform")
st.sidebar.info(f"👤 **{st.session_state.user['name']}**\n\n{st.session_state.user['role']}")

page = st.sidebar.radio(
    "Navigate",
    [
        "🏠 Dashboard",
        "🤖 AI Forecast",
        "📦 Inventory & ABC",
        "🌐 Market & Events",
        "💰 Bills & Employees",
        "➕ Manage Products & Sales",
    ]
)
st.sidebar.divider()
st.sidebar.success("🟢 PostgreSQL Connected")

# PDF Download Section in Sidebar
emp_df_dl = pd.read_sql("SELECT * FROM employees ORDER BY emp_id;", engine)
exp_df_dl = pd.read_sql("SELECT * FROM expenses ORDER BY expense_date DESC;", engine)

if st.sidebar.button("📄 Prepare Full PDF Report", use_container_width=True):
    pdf_bytes = generate_full_pdf_report(inv_df, sales_df, market_df, emp_df_dl, exp_df_dl)
    st.sidebar.download_button(
        label="⬇️ Download All Data (PDF)",
        data=pdf_bytes,
        file_name=f"RetailPulse_Report_{date.today()}.pdf",
        mime="application/pdf",
        use_container_width=True
    )

st.sidebar.divider()
if st.sidebar.button("🚪 Logout", use_container_width=True):
    st.session_state.logged_in = False
    st.session_state.user = None
    st.rerun()

# =========================
# PAGE 1: DASHBOARD HOME
# =========================
if page == "🏠 Dashboard":
    st.title("🛒 RetailPulse AI — Dashboard")
    st.caption(f"Welcome back, {st.session_state.user['name']}! Real-time overview of inventory health, alerts, and revenue.")

    total_rev = (sales_df["quantity"] * sales_df["selling_price"]).sum()
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total Products", len(inv_df))
    col2.metric("Low Stock Alerts", int((inv_df["status"] == "REORDER NEEDED").sum()))
    col3.metric("Total Units in Stock", int(inv_df["stock"].sum()))
    col4.metric("Total Sales Revenue", f"₹{total_rev:,.0f}")

    st.divider()

    left, right = st.columns(2)
    with left:
        st.subheader("📊 Lowest Stock Products (Top 15 Alerts)")
        top_alerts = inv_df.sort_values("stock").head(15)
        fig = px.bar(
            top_alerts, x="product_name", y=["stock", "reorder_level"], barmode="group",
            labels={"value": "Units", "product_name": "Product", "variable": "Metric"}
        )
        st.plotly_chart(fig, use_container_width=True)

    with right:
        st.subheader("📈 Daily Sales Revenue Trend")
        daily_rev = sales_df.assign(revenue=sales_df["quantity"] * sales_df["selling_price"]).groupby("date", as_index=False)["revenue"].sum()
        fig_rev = px.area(daily_rev, x="date", y="revenue", labels={"revenue": "Revenue (₹)", "date": "Date"})
        st.plotly_chart(fig_rev, use_container_width=True)

    st.subheader("⚠️ Smart Reorder Recommendations (Showing Top 10)")
    low_stock = inv_df[inv_df["status"] == "REORDER NEEDED"].sort_values("stock").head(10)
    if low_stock.empty:
        st.success("All products are well stocked!")
    else:
        for _, row in low_stock.iterrows():
            suggested_qty = max(row["reorder_level"] * 2 - row["stock"], 10)
            st.warning(f"**{row['product_name']}**: Only **{row['stock']} {row['unit']}** left (Reorder level: {row['reorder_level']}). Recommended order: **{suggested_qty} {row['unit']}**.")

# =========================
# PAGE 2: AI FORECAST
# =========================
elif page == "🤖 AI Forecast":
    st.title("🤖 AI Demand Forecast")
    st.caption("Linear Trend + Day-of-Week Seasonality powered by your PostgreSQL sales history.")

    f_col1, f_col2 = st.columns([2, 1])
    with f_col1:
        selected_product = st.selectbox("Select a product:", inv_df["product_name"].tolist())
    with f_col2:
        horizon = st.radio("Forecast horizon (days):", [7, 30, 90], horizontal=True)

    prod_sales = sales_df[sales_df["product_name"] == selected_product].groupby("date", as_index=False)["quantity"].sum().sort_values("date")

    if len(prod_sales) >= 7:
        prod_sales["day_of_week"] = prod_sales["date"].dt.dayofweek
        prod_sales["day_index"] = (prod_sales["date"] - prod_sales["date"].min()).dt.days

        slope, intercept = np.polyfit(prod_sales["day_index"], prod_sales["quantity"], 1)
        overall_avg = prod_sales["quantity"].mean()
        dow_factor = (prod_sales.groupby("day_of_week")["quantity"].mean() / overall_avg).to_dict()

        fitted = np.maximum(1.0, (slope * prod_sales["day_index"] + intercept) * prod_sales["day_of_week"].map(lambda d: dow_factor.get(d, 1.0)))
        mae = np.mean(np.abs(prod_sales["quantity"] - fitted))
        mape = np.mean(np.abs((prod_sales["quantity"] - fitted) / prod_sales["quantity"])) * 100

        last_date = prod_sales["date"].max()
        last_idx = prod_sales["day_index"].max()
        future_df = pd.DataFrame({"date": [last_date + timedelta(days=i) for i in range(1, horizon + 1)]})
        future_df["day_of_week"] = future_df["date"].dt.dayofweek
        future_df["day_index"] = [last_idx + i for i in range(1, horizon + 1)]
        future_df["predicted_qty"] = np.round(
            np.maximum(1.0, (slope * future_df["day_index"] + intercept) * future_df["day_of_week"].map(lambda d: dow_factor.get(d, 1.0))),
            1
        )

        prod_inv = inv_df[inv_df["product_name"] == selected_product].iloc[0]
        total_predicted = int(np.ceil(future_df["predicted_qty"].sum()))
        avg_daily_pred = future_df["predicted_qty"].mean()
        days_left = int(prod_inv["stock"] / avg_daily_pred) if avg_daily_pred > 0 else 999

        m1, m2, m3, m4 = st.columns(4)
        m1.metric(f"Predicted {horizon}-Day Demand", f"{total_predicted} {prod_inv['unit']}")
        m2.metric("Current Stock", f"{prod_inv['stock']} {prod_inv['unit']}")
        m3.metric("Days Until Stockout", f"{days_left} days")
        m4.metric("Model Accuracy (100 - MAPE)", f"{max(0, 100 - mape):.1f}% (MAE: {mae:.1f})")

        fig_fc = go.Figure()
        fig_fc.add_trace(go.Scatter(x=prod_sales["date"], y=prod_sales["quantity"], mode="lines", name="Historical Sales"))
        fig_fc.add_trace(go.Scatter(x=future_df["date"], y=future_df["predicted_qty"], mode="lines+markers", name=f"{horizon}-Day Forecast", line=dict(dash="dash", color="orange")))
        fig_fc.update_layout(title=f"{selected_product}: Historical Sales vs. {horizon}-Day Forecast", xaxis_title="Date", yaxis_title=f"Quantity ({prod_inv['unit']})")
        st.plotly_chart(fig_fc, use_container_width=True)
    else:
        st.info("Not enough sales history for this product.")

# =========================
# PAGE 3: INVENTORY & ABC
# =========================
elif page == "📦 Inventory & ABC":
    st.title("📦 Inventory & ABC Classification")
    st.caption("Products grouped by revenue share: A (top ~70%), B (next ~20%), C (remaining ~10%).")

    rev_df = sales_df.assign(revenue=sales_df["quantity"] * sales_df["selling_price"]).groupby("product_name", as_index=False)["revenue"].sum()
    rev_df = rev_df.sort_values("revenue", ascending=False)
    rev_df["rev_share_%"] = (rev_df["revenue"] / rev_df["revenue"].sum() * 100).round(2)
    rev_df["cum_share_%"] = rev_df["rev_share_%"].cumsum().round(2)
    rev_df["ABC_Class"] = rev_df["cum_share_%"].apply(lambda x: "A" if x <= 70 else ("B" if x <= 90 else "C"))

    abc_view = inv_df.merge(rev_df, on="product_name", how="left")

    search = st.text_input("🔍 Search product or category...")
    if search:
        abc_view = abc_view[
            abc_view["product_name"].str.contains(search, case=False, na=False) |
            abc_view["category"].str.contains(search, case=False, na=False)
        ]

    st.dataframe(abc_view, use_container_width=True)

    fig_abc = px.pie(rev_df.head(10), names="product_name", values="revenue", title="Top 10 Products by Revenue Share")
    st.plotly_chart(fig_abc, use_container_width=True)

# =========================
# PAGE 4: MARKET & EVENTS
# =========================
elif page == "🌐 Market & Events":
    st.title("🌐 Market Signals & Supply Events")
    st.caption("View and update wholesale market prices or manage active supply disruption events.")

    prod_map = dict(zip(inv_df["product_name"], inv_df["product_id"]))
    tab_mkt, tab_evt = st.tabs(["💹 Wholesale Market Prices", "🚨 Supply Disruption Events"])

    with tab_mkt:
        c1, c2 = st.columns([1, 1.8])
        with c1:
            st.subheader("Update / Add Market Price")
            with st.form("update_market_form"):
                m_prod = st.selectbox("Select Product", list(prod_map.keys()))
                m_date = st.date_input("Price Date", value=date.today())
                m_price = st.number_input("New Wholesale Price (₹)", min_value=1.0, value=100.0, step=1.0)
                m_source = st.text_input("Source", value="Wholesale Market")
                if st.form_submit_button("Save Market Price", use_container_width=True):
                    pid = int(prod_map[m_prod])
                    with engine.begin() as conn:
                        existing = conn.execute(
                            text("SELECT signal_id FROM market_signals WHERE product_id = :pid ORDER BY date DESC LIMIT 1;"),
                            {"pid": pid}
                        ).fetchone()
                        if existing:
                            conn.execute(
                                text("UPDATE market_signals SET market_price = :mp, date = :d, source = :src WHERE signal_id = :sid;"),
                                {"mp": m_price, "d": m_date, "src": m_source.strip(), "sid": existing[0]}
                            )
                        else:
                            conn.execute(
                                text("INSERT INTO market_signals (date, product_id, market_price, source) VALUES (:d, :pid, :mp, :src);"),
                                {"d": m_date, "pid": pid, "mp": m_price, "src": m_source.strip()}
                            )
                    st.success(f"✅ Updated wholesale price for **{m_prod}** to ₹{m_price:,.2f}!")
                    st.rerun()

        with c2:
            st.subheader("Current Wholesale Market Prices")
            mkt_search = st.text_input("🔍 Search market prices...")
            display_mkt = market_df
            if mkt_search:
                display_mkt = display_mkt[display_mkt["product_name"].str.contains(mkt_search, case=False, na=False)]
            st.dataframe(display_mkt, use_container_width=True)

    with tab_evt:
        c1, c2 = st.columns([1, 1.5])
        with c1:
            st.subheader("Add Supply Event")
            with st.form("add_event_form"):
                evt_cols = [col for col in events_df.columns if col != "event_id"]
                ev_inputs = {}
                for col in evt_cols:
                    col_lower = col.lower()
                    if "date" in col_lower:
                        ev_inputs[col] = st.date_input(col.replace("_", " ").title(), value=date.today())
                    elif "impact" in col_lower or "factor" in col_lower:
                        ev_inputs[col] = st.number_input(col.replace("_", " ").title(), value=1.2, step=0.1)
                    else:
                        ev_inputs[col] = st.text_input(col.replace("_", " ").title())
                if st.form_submit_button("Add Event", use_container_width=True):
                    cols_sql = ", ".join(ev_inputs.keys())
                    vals_sql = ", ".join([f":{k}" for k in ev_inputs.keys()])
                    with engine.begin() as conn:
                        conn.execute(
                            text(f"INSERT INTO supply_events ({cols_sql}) VALUES ({vals_sql});"),
                            ev_inputs
                        )
                    st.success("✅ Added new supply disruption event!")
                    st.rerun()

            if not events_df.empty and "event_id" in events_df.columns:
                st.divider()
                st.subheader("Delete Event")
                with st.form("del_event_form"):
                    del_id = st.selectbox("Select Event ID to Delete", events_df["event_id"].tolist())
                    if st.form_submit_button("Delete Selected Event", use_container_width=True):
                        with engine.begin() as conn:
                            conn.execute(text("DELETE FROM supply_events WHERE event_id = :id;"), {"id": int(del_id)})
                        st.success(f"🗑️ Deleted Event #{del_id}!")
                        st.rerun()

        with c2:
            st.subheader("Active Supply Disruption Events")
            if events_df.empty:
                st.info("No active supply events.")
            else:
                st.dataframe(events_df, use_container_width=True)

# =========================
# PAGE 5: BILLS & EMPLOYEES
# =========================
elif page == "💰 Bills & Employees":
    st.title("💰 Bills, Expenses & Employees")
    st.caption("Track store income, maintenance bills (current, water, rent), and staff salaries.")

    emp_df = pd.read_sql("SELECT * FROM employees ORDER BY emp_id;", engine)
    exp_df = pd.read_sql("SELECT * FROM expenses ORDER BY expense_date DESC;", engine)

    total_income = float((sales_df["quantity"] * sales_df["selling_price"]).sum())
    total_expenses = float(exp_df["amount"].sum()) if not exp_df.empty else 0.0
    total_salary = float(emp_df["monthly_salary"].sum()) if not emp_df.empty else 0.0
    net_profit = total_income - (total_expenses + total_salary)

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Income (Sales)", f"₹{total_income:,.0f}")
    k2.metric("Store Expenses & Bills", f"₹{total_expenses:,.0f}")
    k3.metric("Total Monthly Salary", f"₹{total_salary:,.0f}")
    k4.metric("Net Profit", f"₹{net_profit:,.0f}")

    st.divider()

    tab_bills, tab_emp, tab_summary = st.tabs([
        "🧾 Add Bill / Maintenance",
        "👨‍💼 Manage Employees",
        "📊 Income vs Expense Chart"
    ])

    with tab_bills:
        c1, c2 = st.columns([1, 1.5])
        with c1:
            st.subheader("Add New Bill / Expense")
            with st.form("add_expense_form"):
                e_date = st.date_input("Bill Date", value=date.today())
                e_cat = st.selectbox(
                    "Category",
                    ["Current (Electricity)", "Water Bill", "Shop Rent", "Store Maintenance", "Transport / Delivery", "Internet / WiFi", "Other"]
                )
                e_desc = st.text_input("Description (e.g., EB Bill Dec)")
                e_amt = st.number_input("Amount (₹)", min_value=1.0, value=1000.0)
                if st.form_submit_button("Save Bill", use_container_width=True):
                    with engine.begin() as conn:
                        conn.execute(
                            text("INSERT INTO expenses (expense_date, category, description, amount) VALUES (:d, :c, :desc, :a);"),
                            {"d": e_date, "c": e_cat, "desc": e_desc, "a": e_amt}
                        )
                    st.success(f"✅ Saved {e_cat} bill of ₹{e_amt:,.0f}!")
                    st.rerun()

        with c2:
            st.subheader("Recorded Bills & Maintenance")
            if exp_df.empty:
                st.info("No bills added yet. Use the form on the left to add Current, Water, or Rent bills.")
            else:
                st.dataframe(exp_df, use_container_width=True)

    with tab_emp:
        c1, c2 = st.columns([1, 1.5])
        with c1:
            st.subheader("Add New Employee")
            with st.form("add_emp_form"):
                emp_name = st.text_input("Employee Name")
                emp_role = st.selectbox("Role", ["Cashier", "Sales Staff", "Store Manager", "Stock Helper", "Delivery Boy", "Cleaner"])
                emp_phone = st.text_input("Phone Number")
                emp_sal = st.number_input("Monthly Salary (₹)", min_value=1000.0, value=15000.0, step=500.0)
                emp_join = st.date_input("Joined Date", value=date.today())
                if st.form_submit_button("Add Employee", use_container_width=True):
                    if not emp_name.strip():
                        st.warning("Please enter the employee name.")
                    else:
                        with engine.begin() as conn:
                            conn.execute(
                                text("INSERT INTO employees (full_name, role, phone, monthly_salary, joined_date) VALUES (:n, :r, :p, :s, :j);"),
                                {"n": emp_name.strip(), "r": emp_role, "p": emp_phone.strip(), "s": emp_sal, "j": emp_join}
                            )
                        st.success(f"✅ Added {emp_name} ({emp_role})!")
                        st.rerun()

        with c2:
            st.subheader(f"Staff List ({len(emp_df)} Employees)")
            if emp_df.empty:
                st.info("No employees added yet. Add your first staff member on the left.")
            else:
                st.dataframe(emp_df, use_container_width=True)

    with tab_summary:
        st.subheader("Income vs. Expenses Breakdown")
        summary_data = pd.DataFrame({
            "Category": ["Total Income", "Maintenance & Bills", "Employee Salaries", "Net Profit"],
            "Amount (₹)": [total_income, total_expenses, total_salary, max(0, net_profit)]
        })
        fig_fin = px.bar(summary_data, x="Category", y="Amount (₹)", color="Category", text_auto=".2s")
        st.plotly_chart(fig_fin, use_container_width=True)

        if not exp_df.empty:
            fig_exp = px.pie(exp_df, names="category", values="amount", title="Store Expenses by Category")
            st.plotly_chart(fig_exp, use_container_width=True)

# =========================
# PAGE 6: MANAGE PRODUCTS & SALES
# =========================
elif page == "➕ Manage Products & Sales":
    st.title("➕ Manage Products, Stock & Sales")
    tab1, tab2, tab3, tab4 = st.tabs([
        "🧾 Record New Sale",
        "📦 Update Stock Level",
        "🆕 Add New Product",
        "✏️ Rename / Edit Product"
    ])

    prod_map = dict(zip(inv_df["product_name"], inv_df["product_id"]))

    with tab1:
        with st.form("add_sale_form"):
            p_name = st.selectbox("Product", list(prod_map.keys()))
            s_date = st.date_input("Sale Date", value=date.today())
            s_qty = st.number_input("Quantity Sold", min_value=1, value=5)
            s_price = st.number_input("Selling Price (₹)", min_value=1.0, value=50.0)
            submitted = st.form_submit_button("Save Sale to Database", use_container_width=True)
            if submitted:
                with engine.begin() as conn:
                    conn.execute(
                        text("INSERT INTO sales (date, product_id, quantity, selling_price) VALUES (:d, :pid, :q, :p)"),
                        {"d": s_date, "pid": int(prod_map[p_name]), "q": s_qty, "p": s_price}
                    )
                st.success(f"✅ Saved sale of {s_qty} x {p_name} to PostgreSQL!")
                st.rerun()

    with tab2:
        with st.form("update_stock_form"):
            u_name = st.selectbox("Select Product to Update", list(prod_map.keys()))
            new_stock = st.number_input("New Stock Quantity", min_value=0, value=50)
            updated = st.form_submit_button("Update Stock Level", use_container_width=True)
            if updated:
                with engine.begin() as conn:
                    conn.execute(
                        text("UPDATE inventory SET stock = :st WHERE product_id = :pid"),
                        {"st": new_stock, "pid": int(prod_map[u_name])}
                    )
                st.success(f"✅ Updated stock for {u_name} to {new_stock}!")
                st.rerun()
