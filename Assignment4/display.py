# Flask application for displaying player analytics and champion usage from Riot API data.
import os

import requests
import json
from pathlib import Path
from flask import Flask, render_template, request, session
from bs4 import BeautifulSoup

from champUsage import calculate_champion_usage
from playerAnalytics import analyze_matches, get_unit_details
from riot_api import (
    get_matches_by_id,
    get_puuid_by_riot_id,
    get_recent_match_ids,
    get_recent_matches,
    load_api_key,
)


REGIONS = ("americas", "asia", "europe", "sea")
MAX_MATCHES = 20


def fetch_live_patch_notes(source_url):
    response = requests.get(source_url, timeout=20)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    main = soup.find("main")
    if not main:
        raise ValueError("Riot patch page did not contain article content.")

    return main.get_text("\n", strip=True)

# From Riot API documentation, these are common error messages for certain HTTP status codes.
def riot_error_message(status_code):
    messages = {
        403: "Riot rejected the API key. Check that it is valid and enabled.",
        404: "That Riot ID or its match data could not be found.",
        429: "Riot's rate limit was reached. Wait a little and try again.",
    }
    return messages.get(
        status_code,
        f"Riot returned an error (HTTP {status_code}). Check the ID and region.",
    )


def create_app():
    app = Flask(__name__)
    app.secret_key = os.environ.get("FLASK_SECRET_KEY") or os.urandom(32)

    # Home route
    @app.route("/", methods=["GET", "POST"])
    def home():
        saved_player = session.get("recent_player")
        if request.method == "POST":
            form = {
                "game_name": request.form.get("game_name", "").strip(),
                "tag_line": request.form.get("tag_line", "").strip(),
                "region": request.form.get("region", "americas"),
                "count": request.form.get("count", "10"),
            }
            session.pop("recent_player", None)
            should_analyze = True
        elif saved_player:
            form = {
                **saved_player,
                "count": str(saved_player["count"]),
            }
            should_analyze = True
        else:
            form = {
                "game_name": "",
                "tag_line": "",
                "region": "americas",
                "count": "10",
            }
            should_analyze = False

        error = None
        summary = None
        matches = []

        if should_analyze:
            if not form["game_name"] or not form["tag_line"]:
                error = "Enter both your Riot ID game name and tagline."
            elif form["region"] not in REGIONS:
                error = "Choose a valid routing region."
            else:
                try:
                    count = int(form["count"])
                    if not 1 <= count <= MAX_MATCHES:
                        raise ValueError
                except ValueError:
                    error = f"Choose between 1 and {MAX_MATCHES} matches."

            if error is None:
                try:
                    api_key = load_api_key()
                    match_data, puuid = get_recent_matches(
                        form["game_name"],
                        form["tag_line"],
                        form["region"],
                        count,
                        api_key,
                    )
                    summary, matches = analyze_matches(match_data, puuid)
                    if not matches:
                        error = "No recent TFT matches were found for that player."
                    else:
                        session["recent_player"] = {
                            "game_name": form["game_name"],
                            "tag_line": form["tag_line"],
                            "region": form["region"],
                            "count": count,
                        }
                except RuntimeError as exception:
                    error = str(exception)
                except requests.HTTPError as exception:
                    status_code = (
                        exception.response.status_code
                        if exception.response is not None
                        else 500
                    )
                    error = riot_error_message(status_code)
                except requests.RequestException:
                    error = (
                        "Could not connect to Riot. "
                        "Check your connection and try again."
                    )
                except (KeyError, TypeError, ValueError, OverflowError, OSError):
                    error = "Riot returned match data in an unexpected format."

        return render_template(
            "index.html",
            form=form,
            regions=REGIONS,
            max_matches=MAX_MATCHES,
            error=error,
            summary=summary,
            matches=matches,
        )

    # Champion Usage route
    @app.route("/champion-usage")
    def champion_usage():
        form = session.get("recent_player")
        error = None
        usage = []
        usage_by_match = []
        matches_analyzed = 0
        boards_analyzed = 0
        match_ids = []

        if not form:
            error = "Run a player lookup first, then open Champion Usage from its results."
            form = {
                "game_name": "",
                "tag_line": "",
                "region": "americas",
                "count": 10,
            }
        elif form["region"] not in REGIONS:
            error = "Choose a valid routing region."
        else:
            try:
                count = int(form["count"])
                if not 1 <= count <= MAX_MATCHES:
                    raise ValueError
            except ValueError:
                error = f"Choose between 1 and {MAX_MATCHES} matches."

        if error is None:
            try:
                api_key = load_api_key()
                puuid = get_puuid_by_riot_id(
                    form["game_name"],
                    form["tag_line"],
                    form["region"],
                    api_key,
                )
                match_ids = get_recent_match_ids(
                    puuid, form["region"], count, api_key
                )
                match_data = get_matches_by_id(
                    match_ids, form["region"], api_key
                )
                analysis = calculate_champion_usage(match_data)
                usage = analysis["champions"]
                for champion in usage:
                    champion["details"] = get_unit_details(champion["champion"])
                usage_by_match = sorted(
                    usage,
                    key=lambda champion: (
                        -champion["match_usage_percent"],
                        -champion["board_usage_percent"],
                        champion["champion"],
                    ),
                )
                matches_analyzed = analysis["matches_sampled"]
                boards_analyzed = analysis["boards_sampled"]
                if not usage:
                    error = "No champion usage data was found in those matches."
            except RuntimeError as exception:
                error = str(exception)
            except requests.HTTPError as exception:
                status_code = (
                    exception.response.status_code
                    if exception.response is not None
                    else 500
                )
                error = riot_error_message(status_code)
            except requests.RequestException:
                error = (
                    "Could not connect to Riot. "
                    "Check your connection and try again."
                )
            except (KeyError, TypeError, ValueError):
                error = "Riot returned match data in an unexpected format."

        return render_template(
            "champion_usage.html",
            form=form,
            regions=REGIONS,
            max_matches=MAX_MATCHES,
            error=error,
            usage=usage,
            usage_by_match=usage_by_match,
            matches_analyzed=matches_analyzed,
            boards_analyzed=boards_analyzed,
            match_ids=match_ids,
        )

    @app.route("/beginner-guide")
    def beginner_guide():
        guide_path = Path(app.root_path) / "beginnerGuide.json"

        with guide_path.open("r", encoding="utf-8") as file:
            guide = json.load(file)

        return render_template(
            "beginner_guide.html",
            guide_sections=guide.get("sections", []),
            tips=guide.get("tips", []),
        )
    
    #reads patchNotes.json and sends its data to patch_notes.html
    @app.route("/patch_notes")
    def patch_notes():
        notes_path = Path(app.root_path) / "patchNotes.json"

        with notes_path.open("r", encoding="utf-8") as file:
            patch_notes = json.load(file)

        selected_version = request.args.get("version")
        if selected_version:
            selected_patch = next(
                (
                    patch
                    for patch in patch_notes
                    if patch.get("version") == selected_version
                ),
                None,
            )
        else:
            selected_patch = patch_notes[0] if patch_notes else None

        live_text = ""
        live_error = None
        if selected_patch and selected_patch.get("source_url"):
            try:
                live_text = fetch_live_patch_notes(selected_patch["source_url"])
            except (requests.RequestException, ValueError):
                live_error = (
                    "Live Riot patch notes could not be loaded. "
                    "Showing the saved notes instead."
                )

        return render_template(
            "patch_notes.html",
            patch_notes=patch_notes,
            selected_patch=selected_patch,
            selected_version=selected_version,
            live_text=live_text,
            live_error=live_error,
        )

    return app
