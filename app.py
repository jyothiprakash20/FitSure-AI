
from flask import Flask, render_template, request, jsonify
from werkzeug.utils import secure_filename
from pypdf import PdfReader
from dotenv import load_dotenv
import os
import uuid
import requests
import time
import json
import re
import sqlite3

load_dotenv()

app = Flask(__name__)

app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
app.config["UPLOAD_FOLDER"] = "uploads"

os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

DATABASE = "fitsure_history.db"

# ==========================================
# DATABASE
# ==========================================

def get_db_connection():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    connection = get_db_connection()

    connection.execute("""
        CREATE TABLE IF NOT EXISTS analysis_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_model TEXT NOT NULL,
            accessory_model TEXT NOT NULL,
            compatibility_score INTEGER,
            compatibility_status TEXT,
            confidence_level TEXT,
            ai_analysis TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    connection.commit()
    connection.close()


initialize_database()


def save_analysis(device, accessory, score, status, confidence, analysis):
    connection = get_db_connection()

    cursor = connection.execute("""
        INSERT INTO analysis_history (
            device_model,
            accessory_model,
            compatibility_score,
            compatibility_status,
            confidence_level,
            ai_analysis
        )
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        device,
        accessory,
        score,
        status,
        confidence,
        analysis
    ))

    analysis_id = cursor.lastrowid

    connection.commit()
    connection.close()

    return analysis_id


# ==========================================
# HOME AND PAGE ROUTES
# ==========================================

@app.route("/")
def home():
    return render_template("index.html")


@app.route("/dashboard")
def dashboard():
    return render_template("dashboard.html")


@app.route("/result")
def result():
    return render_template("result.html")


# ==========================================
# ANALYSIS HISTORY API
# ==========================================

@app.route("/history", methods=["GET"])
def analysis_history():

    connection = get_db_connection()

    records = connection.execute("""
        SELECT
            id,
            device_model,
            accessory_model,
            compatibility_score,
            compatibility_status,
            confidence_level,
            created_at
        FROM analysis_history
        ORDER BY id DESC
        LIMIT 100
    """).fetchall()

    connection.close()

    return jsonify({
        "success": True,
        "history": [dict(record) for record in records]
    })


@app.route("/history/<int:analysis_id>", methods=["GET"])
def get_history_item(analysis_id):

    connection = get_db_connection()

    record = connection.execute("""
        SELECT *
        FROM analysis_history
        WHERE id = ?
    """, (analysis_id,)).fetchone()

    connection.close()

    if not record:
        return jsonify({
            "success": False,
            "message": "Analysis record not found."
        }), 404

    return jsonify({
        "success": True,
        "analysis": dict(record)
    })


# ==========================================
# AI RESPONSE PARSER
# ==========================================

def parse_ai_result(ai_content, total_pages=None):

    result = {
        "compatibility_score": None,
        "compatibility_status": "Insufficient Information",
        "confidence_level": "Low",
        "device_specifications": "Not available",
        "accessory_specifications": "Not available",
        "compatibility_analysis": "Analysis unavailable.",
        "safety_warnings": "Check the manufacturer's safety instructions.",
        "final_recommendation": "Insufficient evidence to confirm compatibility.",
        "evidence": []
    }

    try:

        if not isinstance(ai_content, str) or not ai_content.strip():
            raise ValueError("Empty AI response")

        cleaned = ai_content.strip()

        # Remove Markdown code fences
        cleaned = re.sub(
            r"^```(?:json)?\s*|\s*```$",
            "",
            cleaned,
            flags=re.IGNORECASE
        ).strip()

        # Extract JSON object
        start = cleaned.find("{")
        end = cleaned.rfind("}")

        if start == -1 or end == -1:
            raise ValueError("JSON object not found")

        cleaned = cleaned[start:end + 1]

        data = json.loads(cleaned)

        if not isinstance(data, dict):
            raise ValueError("Invalid JSON structure")

        # Score
        score = data.get("compatibility_score")

        if isinstance(score, (int, float)) and not isinstance(score, bool):
            if 0 <= score <= 100:
                result["compatibility_score"] = round(score)

        # Status
        allowed_statuses = [
            "Compatible",
            "Partially Compatible",
            "Not Compatible",
            "Insufficient Information"
        ]

        status = data.get("compatibility_status")

        if isinstance(status, str):
            status = status.strip()

            if status in allowed_statuses:
                result["compatibility_status"] = status

        # Confidence
        confidence = data.get("confidence_level")

        if isinstance(confidence, str):
            confidence = confidence.strip().capitalize()

            if confidence in ["High", "Medium", "Low"]:
                result["confidence_level"] = confidence

        # Report sections
        report_fields = [
            "device_specifications",
            "accessory_specifications",
            "compatibility_analysis",
            "safety_warnings",
            "final_recommendation"
        ]

        for key in report_fields:

            value = data.get(key)

            if isinstance(value, str) and value.strip():
                result[key] = value.strip()

        # Evidence validation
        evidence = data.get("evidence", [])

        if isinstance(evidence, list):

            for item in evidence:

                if not isinstance(item, dict):
                    continue

                page = item.get("page")

                try:
                    page = int(page)
                except (ValueError, TypeError):
                    continue

                if page < 1:
                    continue

                if total_pages is not None and page > total_pages:
                    continue

                result["evidence"].append({
                    "page": page,
                    "specification": str(
                        item.get("specification", "Not specified")
                    ),
                    "value": str(
                        item.get("value", "Not specified")
                    ),
                    "relevance": str(
                        item.get("relevance", "Not specified")
                    )
                })

        # Consistency checks
        if result["compatibility_status"] == "Insufficient Information":

            result["compatibility_score"] = None
            result["confidence_level"] = "Low"

        elif result["compatibility_status"] == "Not Compatible":

            if result["compatibility_score"] is None:
                result["compatibility_score"] = 0

        elif result["compatibility_status"] == "Compatible":

            if result["compatibility_score"] is None:
                result["compatibility_status"] = "Insufficient Information"
                result["confidence_level"] = "Low"

        print("AI JSON PARSED SUCCESSFULLY")

    except (json.JSONDecodeError, TypeError, ValueError) as error:

        print("AI JSON PARSING ERROR:", str(error))
        print("RAW AI RESPONSE:", ai_content)

        result["compatibility_analysis"] = (
            "The AI response could not be converted into structured results. "
            "Please try the analysis again."
        )

    return result


# ==========================================
# UNIVERSAL AI COMPATIBILITY ANALYSIS
# ==========================================

def analyze_compatibility(device_model, accessory_model, manual_text):

    api_key = os.getenv("OPENROUTER_API_KEY")

    if not api_key:
        raise ValueError("OpenRouter API key not found in .env file.")

    url = "https://openrouter.ai/api/v1/chat/completions"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-OpenRouter-Title": "FitSure AI"
    }

    prompt = f"""
You are FitSure AI, an advanced universal electronic product
compatibility analysis system.

Your job is to determine whether two electronic products,
devices, accessories or components can work together safely
and correctly.

PRODUCT 1 / MAIN DEVICE:
{device_model}

PRODUCT 2 / ACCESSORY OR CONNECTED DEVICE:
{accessory_model}

UPLOADED PRODUCT MANUAL:
{manual_text[:14000]}

==================================================
SUPPORTED PRODUCT CATEGORIES
==================================================

You must support all electronic product categories, including:

1. Smartphones and mobile phones.
2. Laptops and desktop computers.
3. Tablets and e-readers.
4. Smartwatches and fitness trackers.
5. Earbuds, headphones and headsets.
6. Chargers, adapters and power supplies.
7. USB, HDMI, DisplayPort and other cables.
8. Power banks and batteries.
9. TVs, monitors and projectors.
10. Gaming consoles and gaming accessories.
11. Keyboards, mice and input devices.
12. Cameras and photography equipment.
13. Printers and scanners.
14. Speakers, microphones and audio systems.
15. Routers, modems and networking devices.
16. SSDs, HDDs, memory cards and storage devices.
17. CPUs, GPUs, RAM and PC components.
18. Smart-home and IoT devices.
19. Other electronic products and accessories.

Do not assume that every analysis is about charging.

==================================================
TECHNICAL COMPATIBILITY CHECKS
==================================================

Identify and evaluate only the specifications relevant
to the two products being compared.

Possible checks include:

1. Connector and port compatibility.
2. Voltage requirements and output.
3. Current requirements and output.
4. Power consumption and wattage.
5. Charging standards and protocols.
6. USB standards and data transfer.
7. HDMI, DisplayPort and video standards.
8. Bluetooth versions and profiles.
9. Wi-Fi standards and frequency bands.
10. Operating system compatibility.
11. Software, driver and firmware requirements.
12. CPU, GPU and memory requirements.
13. Storage interface and capacity support.
14. RAM type, speed and compatibility.
15. Audio formats and supported codecs.
16. Battery specifications.
17. Network and communication protocols.
18. Physical dimensions and mounting compatibility.
19. Hardware limitations.
20. Manufacturer restrictions.
21. Safety and electrical risks.

Do not evaluate irrelevant specifications.

==================================================
STRICT ACCURACY RULES
==================================================

- Never invent technical specifications.
- Never assume two products are compatible just because
  their connectors physically fit.
- Use the uploaded PDF as the primary evidence source.
- Use established knowledge only when the exact product
  specifications are reliably known.
- Clearly distinguish verified information from unverified
  information.
- Never claim that a specification appears in the PDF
  unless it actually appears there.
- Use the actual PDF page numbers shown in the extracted text.
- Never invent PDF evidence references.
- If the manual does not contain the required information,
  clearly mention what is missing.
- Do not treat marketing descriptions as technical proof.
- Do not claim a product is safe without sufficient evidence.
- If either product cannot be identified reliably,
  explain the limitation.
- If a technical specification is irrelevant to the
  particular product pair, do not demand it.

==================================================
SCORING SYSTEM
==================================================

90-100:
Strong compatibility with sufficient technical evidence.

70-89:
Compatible with minor limitations.

40-69:
Partially compatible or significant limitations.

1-39:
Major incompatibility.

0:
Confirmed technical incompatibility.

null:
Insufficient information to make a reliable decision.

Do not assign scores just to fill the field.

==================================================
CONFIDENCE SYSTEM
==================================================

High:
Important technical specifications are verified and
sufficient evidence supports the conclusion.

Medium:
Some important specifications remain unverified,
but available evidence supports a limited conclusion.

Low:
Insufficient, missing or unreliable technical evidence.

==================================================
FINAL DECISION RULES
==================================================

Compatible:
The relevant technical requirements are satisfied.

Partially Compatible:
The products can work together with limitations,
reduced functionality or additional requirements.

Not Compatible:
A verified technical incompatibility exists.

Insufficient Information:
Available evidence is not sufficient to determine compatibility.

If status is Insufficient Information:
- compatibility_score must be null.
- confidence_level must be Low.
- Clearly explain the missing information.

==================================================
PDF EVIDENCE
==================================================

For each important specification found in the PDF,
include its actual page number, specification name,
verified value and relevance.

Only include evidence that genuinely appears in the PDF.

If no relevant evidence is available, return an empty
evidence array.

==================================================
OUTPUT FORMAT
==================================================

Return ONLY one valid JSON object.

Do not return Markdown.
Do not use code fences.
Do not include text outside JSON.

Use exactly these keys:

{{
    "compatibility_score": null,
    "compatibility_status": "Insufficient Information",
    "confidence_level": "Low",
    "device_specifications": "Verified specifications of the main device.",
    "accessory_specifications": "Verified specifications of the accessory or second product.",
    "compatibility_analysis": "Detailed comparison of relevant technical specifications, explaining compatibility and limitations.",
    "safety_warnings": "Relevant product safety warnings and potential risks.",
    "final_recommendation": "Clear recommendation based on verified evidence.",
    "evidence": [
        {{
            "page": 1,
            "specification": "Actual specification found in the PDF",
            "value": "Actual verified value",
            "relevance": "Why this specification matters"
        }}
    ]
}}

Allowed compatibility_status:
Compatible
Partially Compatible
Not Compatible
Insufficient Information

Allowed confidence_level:
High
Medium
Low
"""

    payload = {
        "model": "openrouter/free",

        "messages": [
            {
                "role": "system",
                "content": (
                    "You are FitSure AI, a universal electronic "
                    "product compatibility analyst. "
                    "Return one valid JSON object only. "
                    "Never invent specifications or evidence."
                )
            },
            {
                "role": "user",
                "content": prompt
            }
        ],

        "temperature": 0.1,
        "max_tokens": 3500,
        "stream": False
    }

    for attempt in range(3):

        try:

            response = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=90
            )

            if response.status_code == 429:

                if attempt < 2:
                    time.sleep(5 * (attempt + 1))
                    continue

                raise ValueError(
                    "OpenRouter free model rate limit exceeded. "
                    "Please try again later."
                )

            if response.status_code == 401:
                raise ValueError("Invalid OpenRouter API key.")

            if response.status_code == 402:
                raise ValueError(
                    "OpenRouter account quota is insufficient."
                )

            if response.status_code >= 500:

                if attempt < 2:
                    time.sleep(3 * (attempt + 1))
                    continue

                raise ValueError(
                    "OpenRouter server is temporarily unavailable."
                )

            response.raise_for_status()

            data = response.json()

            if data.get("error"):
                raise ValueError(str(data["error"]))

            choices = data.get("choices", [])

            if not choices:
                raise ValueError("AI did not return any response.")

            choice = choices[0]
            message = choice.get("message", {})

            ai_content = message.get("content")

            if isinstance(ai_content, list):

                text_parts = []

                for item in ai_content:

                    if isinstance(item, dict) and item.get("text"):
                        text_parts.append(item["text"])

                ai_content = "\n".join(text_parts).strip()

            elif isinstance(ai_content, str):

                ai_content = ai_content.strip()

            else:

                ai_content = ""

            if not ai_content:
                raise ValueError("AI returned an empty response.")

            # Detect incomplete responses
            finish_reason = choice.get("finish_reason")

            if finish_reason == "length":
                raise ValueError(
                    "AI response was truncated. Please try again."
                )

            print("AI RESPONSE RECEIVED SUCCESSFULLY")

            return ai_content

        except requests.exceptions.Timeout:

            if attempt == 2:
                raise ValueError("OpenRouter request timed out.")

            time.sleep(3)

        except requests.exceptions.ConnectionError:

            raise ValueError("Unable to connect to OpenRouter.")

        except requests.exceptions.HTTPError:

            raise ValueError(
                "OpenRouter request failed. "
                "Please check the API service."
            )

    raise ValueError("AI analysis could not be completed.")


# ==========================================
# PDF UPLOAD AND ANALYSIS ROUTE
# ==========================================

@app.route("/analyze", methods=["POST"])
def analyze():

    device_model = request.form.get(
        "device_model", ""
    ).strip()

    accessory_model = request.form.get(
        "accessory_model", ""
    ).strip()

    manual = request.files.get("manual")

    if not device_model or not accessory_model:

        return jsonify({
            "success": False,
            "message": "Please enter both device and accessory models."
        }), 400

    if not manual or not manual.filename:

        return jsonify({
            "success": False,
            "message": "Please upload a product manual PDF."
        }), 400

    if not manual.filename.lower().endswith(".pdf"):

        return jsonify({
            "success": False,
            "message": "Only PDF files are allowed."
        }), 400

    file_path = None

    try:

        filename = secure_filename(manual.filename)

        if not filename:
            raise ValueError("Invalid PDF filename.")

        unique_name = f"{uuid.uuid4().hex}_{filename}"

        file_path = os.path.join(
            app.config["UPLOAD_FOLDER"],
            unique_name
        )

        manual.save(file_path)

        if os.path.getsize(file_path) == 0:
            raise ValueError("Uploaded PDF is empty.")

        # ==================================
        # PDF TEXT EXTRACTION
        # ==================================

        with open(file_path, "rb") as pdf_file:

            reader = PdfReader(pdf_file, strict=False)

            if reader.is_encrypted:

                try:
                    decrypt_result = reader.decrypt("")

                    if not decrypt_result:
                        raise ValueError("Password-protected PDF.")

                except Exception:
                    raise ValueError("Password-protected PDF.")

            total_pages = len(reader.pages)

            extracted_pages = []

            for page_number, page in enumerate(
                reader.pages,
                start=1
            ):

                page_text = page.extract_text() or ""

                if page_text.strip():

                    extracted_pages.append(
                        f"\n[PDF PAGE {page_number}]\n{page_text}"
                    )

            extracted_text = "\n".join(extracted_pages)

        if not extracted_text.strip():

            return jsonify({
                "success": False,
                "message": (
                    "PDF has no readable text. "
                    "Please upload a text-based PDF."
                )
            }), 400

        print("PDF TEXT EXTRACTED SUCCESSFULLY")
        print("TOTAL PDF PAGES:", total_pages)
        print("EXTRACTED CHARACTERS:", len(extracted_text))

        # ==================================
        # AI ANALYSIS
        # ==================================

        ai_result = analyze_compatibility(
            device_model,
            accessory_model,
            extracted_text
        )

        # ==================================
        # STRUCTURED RESULT
        # ==================================

        compatibility = parse_ai_result(
            ai_result,
            total_pages
        )

        # ==================================
        # SAVE HISTORY
        # ==================================

        analysis_id = save_analysis(
            device_model,
            accessory_model,
            compatibility["compatibility_score"],
            compatibility["compatibility_status"],
            compatibility["confidence_level"],
            ai_result
        )

        print("AI ANALYSIS COMPLETED")
        print("ANALYSIS ID:", analysis_id)

        return jsonify({

            "success": True,

            "message": "AI compatibility analysis completed!",

            "analysis_id": analysis_id,

            "device_model": device_model,

            "accessory_model": accessory_model,

            "manual_text": extracted_text[:12000],

            "ai_analysis": ai_result,

            "compatibility": compatibility

        })

    except Exception as error:

        print(
            "FITSURE AI ERROR:",
            type(error).__name__,
            str(error)
        )

        return jsonify({
            "success": False,
            "message": f"AI analysis failed: {str(error)}"
        }), 500

    finally:

        if file_path and os.path.exists(file_path):

            try:
                os.remove(file_path)

            except OSError:
                print("Could not remove temporary PDF file.")


# ==========================================
# FILE SIZE ERROR HANDLER
# ==========================================

@app.errorhandler(413)
def file_too_large(error):

    return jsonify({
        "success": False,
        "message": "PDF size must be 10 MB or less."
    }), 413


# ==========================================
# RUN FLASK APPLICATION
# ==========================================

if __name__ == "__main__":

    app.run(debug=True)
