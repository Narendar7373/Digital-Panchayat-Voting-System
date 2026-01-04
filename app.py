import os
import uuid
from flask import Flask, render_template, request, redirect, session
from dotenv import load_dotenv
from supabase import create_client

# ================= SETUP =================
load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

# ================= SYMBOLS =================
ELECTION_SYMBOLS = ["🌸", "🚲", "🏠", "🌳", "🔔", "📖", "☂️", "🐓", "🐄", "🪔"]

# ================= HELPERS =================
def all_voters_voted():
    total = supabase.table("voters").select("voter_id", count="exact").execute()
    voted = supabase.table("voters").select("voter_id", count="exact").eq("has_voted", True).execute()
    return total.count == voted.count

def get_next_symbol(table, ward=None):
    q = supabase.table(table).select("symbol")
    if ward:
        q = q.eq("ward_number", ward)
    used = [x["symbol"] for x in q.execute().data if x.get("symbol")]
    for s in ELECTION_SYMBOLS:
        if s not in used:
            return s
    return "❓"

def upload_pdf(file, folder):
    if not file or not file.filename.lower().endswith(".pdf"):
        raise Exception("Invalid PDF")

    file.seek(0, os.SEEK_END)
    if file.tell() > 1024 * 1024:
        raise Exception("PDF must be less than 1MB")
    file.seek(0)

    filename = f"{uuid.uuid4()}.pdf"
    path = f"{folder}/{filename}"

    supabase.storage.from_("nomination-documents").upload(
        path, file.read(), {"content-type": "application/pdf"}
    )
    return supabase.storage.from_("nomination-documents").get_public_url(path)

# ================= ROUTES =================

@app.route("/")
def index():
    return render_template("index.html")

# ---------- VOTER ----------
@app.route("/voter", methods=["GET", "POST"])
def voter_login():
    if all_voters_voted():
        return "<script>alert('All voters have voted');location='/'</script>"

    if request.method == "POST":
        voter = supabase.table("voters") \
            .select("*") \
            .eq("voter_id", request.form["voter_id"].upper()) \
            .eq("dob", request.form["dob"]).execute()

        if not voter.data:
            return "<script>alert('Invalid voter details');history.back()</script>"

        if voter.data[0]["has_voted"]:
            return "<script>alert('Already voted');location='/'</script>"

        return redirect(f"/vote/{voter.data[0]['voter_id']}")

    return render_template("login.html")

@app.route("/vote/<voter_id>", methods=["GET", "POST"])
def vote(voter_id):
    voter = supabase.table("voters").select("has_voted,ward_number") \
        .eq("voter_id", voter_id).execute().data[0]

    if voter["has_voted"]:
        return "<script>alert('Already voted');location='/'</script>"

    # ✅ ONLY APPROVED CANDIDATES
    sarpanch = supabase.table("sarpanch_nominations") \
        .select("*").eq("status", "APPROVED").execute().data

    ward = supabase.table("ward_nominations") \
        .select("*") \
        .eq("ward_number", voter["ward_number"]) \
        .eq("status", "APPROVED") \
        .execute().data

    if request.method == "POST":
        for table, cid in [
            ("sarpanch_nominations", request.form["sarpanch"]),
            ("ward_nominations", request.form["ward"])
        ]:
            vc = supabase.table(table).select("vote_count") \
                .eq("id", cid).execute().data[0]["vote_count"]
            supabase.table(table).update({"vote_count": vc + 1}) \
                .eq("id", cid).execute()

        supabase.table("voters").update({"has_voted": True}) \
            .eq("voter_id", voter_id).execute()

        return "<script>alert('Vote submitted successfully');location='/'</script>"

    return render_template(
        "vote.html",
        voter_id=voter_id,
        sarpanch=sarpanch,
        ward=ward
    )

# ---------- REGISTRATION ----------
@app.route("/register/sarpanch", methods=["GET", "POST"])
def register_sarpanch():
    if request.method == "POST":
        pdf_url = upload_pdf(request.files["support_document"], "sarpanch")
        supabase.table("sarpanch_nominations").insert({
            "candidate_name": request.form["candidate_name"],
            "symbol": get_next_symbol("sarpanch_nominations"),
            "support_document": pdf_url,
            "vote_count": 0,
            "status": "PENDING"   # ✅ NEW
        }).execute()
        return "<script>alert('Sarpanch registered. Awaiting admin approval');location='/'</script>"
    return render_template("sarpanch_register.html")

@app.route("/register/ward", methods=["GET", "POST"])
def register_ward():
    if request.method == "POST":
        ward_no = request.form["ward_number"]
        pdf_url = upload_pdf(request.files["support_document"], f"ward/{ward_no}")
        supabase.table("ward_nominations").insert({
            "ward_number": ward_no,
            "candidate_name": request.form["candidate_name"],
            "symbol": get_next_symbol("ward_nominations", ward_no),
            "support_document": pdf_url,
            "vote_count": 0,
            "status": "PENDING"   # ✅ NEW
        }).execute()
        return "<script>alert('Ward candidate registered. Awaiting admin approval');location='/'</script>"
    return render_template("ward_register.html")

# ---------- ADMIN ----------
@app.route("/admin", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        admin = supabase.table("admin").select("*") \
            .eq("username", request.form["username"]) \
            .eq("password", request.form["password"]).execute()

        if admin.data:
            session["admin_logged_in"] = True
            return redirect("/admin/dashboard")
        return render_template("admin_login.html", error=True)

    return render_template("admin_login.html")
@app.route("/admin/notifications")
def admin_notifications():
    if not session.get("admin_logged_in"):
        return redirect("/admin")
    return render_template("admin_notifications.html")

@app.route("/admin/dashboard")
def admin_dashboard():
    if not session.get("admin_logged_in"):
        return redirect("/admin")

    voters = supabase.table("voters").select("voter_id", count="exact").execute()
    voted = supabase.table("voters").select("voter_id", count="exact") \
        .eq("has_voted", True).execute()

    turnout = round((voted.count / voters.count) * 100, 2) if voters.count else 0

    # ✅ PENDING CANDIDATES
    sarpanch_pending = supabase.table("sarpanch_nominations") \
        .select("*").eq("status", "PENDING").execute().data

    ward_pending = supabase.table("ward_nominations") \
        .select("*").eq("status", "PENDING").execute().data

    return render_template(
        "admin_dashboard.html",
        total_voters=voters.count,
        total_votes_cast=voted.count,
        turnout=turnout,
        sarpanch=supabase.table("sarpanch_nominations").select("*").execute().data,
        ward=supabase.table("ward_nominations").select("*").execute().data,
        sarpanch_pending=sarpanch_pending,
        ward_pending=ward_pending
    )

# ---------- ADMIN VERIFY ----------
@app.route("/admin/verify-candidate", methods=["POST"])
def verify_candidate():
    if not session.get("admin_logged_in"):
        return redirect("/admin")

    table = request.form["table"]   # sarpanch_nominations / ward_nominations
    cid = request.form["id"]
    action = request.form["action"] # APPROVED / REJECTED

    supabase.table(table).update({"status": action}) \
        .eq("id", cid).execute()

    return redirect("/admin/dashboard")

# ---------- RESET & LOGOUT (UNCHANGED) ----------
@app.route("/admin/reset", methods=["POST"])
def admin_reset():
    if not session.get("admin_logged_in"):
        return redirect("/admin")

    admin = supabase.table("admin").select("*") \
        .eq("username", request.form["username"]) \
        .eq("password", request.form["password"]).execute()

    if not admin.data:
        return "<script>alert('Invalid admin credentials');location='/admin/dashboard'</script>"

    supabase.table("voters").update({"has_voted": False}).neq("voter_id", "").execute()
    supabase.table("sarpanch_nominations").update({"vote_count": 0}).neq("id", 0).execute()
    supabase.table("ward_nominations").update({"vote_count": 0}).neq("id", 0).execute()

    return "<script>alert('Election reset successful');location='/admin/dashboard'</script>"

@app.route("/admin/reset-registrations", methods=["POST"])
def admin_reset_registrations():
    if not session.get("admin_logged_in"):
        return redirect("/admin")

    admin = supabase.table("admin").select("*") \
        .eq("username", request.form["username"]) \
        .eq("password", request.form["password"]).execute()

    if not admin.data:
        return "<script>alert('Invalid admin credentials');location='/admin/dashboard'</script>"

    supabase.table("sarpanch_nominations").delete().neq("id", 0).execute()
    supabase.table("ward_nominations").delete().neq("id", 0).execute()

    return "<script>alert('All registrations deleted');location='/admin/dashboard'</script>"

@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect("/")

# ================= RUN =================
if __name__ == "__main__":
    app.run(debug=True)
