# This is what analyzes match data retrieved from the Riot API for one player.
from datetime import datetime
from functools import lru_cache
import re
from urllib.parse import quote

import requests


DDRAGON_VERSIONS = ("16.1.1", "16.24.1", "16.22.1")
DDRAGON_BASE_URL = "https://ddragon.leagueoflegends.com/cdn"
REQUEST_TIMEOUT = 20


def _normalize_identifier(value):
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _variant_identifier(value):
    identifier = _normalize_identifier(value)
    identifier = re.sub(r"^da", "", identifier)
    identifier = re.sub(r"^19", "", identifier)
    return re.sub(r"19$", "", identifier)


def _set18_api_alias(champion_id):
    alias = re.sub(r"^DA_18_", "", champion_id)
    alias = re.sub(r"^DA_", "", alias)
    alias = re.sub(r"18(?:_(?:AP|AD|Base))?$", "", alias)
    alias = re.sub(r"_?(?:AP|AD|Base)$", "", alias)
    return f"TFT18_{alias}"


def _unit_identifier(value):
    value = re.sub(r"^TFT\d+_", "", value, flags=re.IGNORECASE)
    return _variant_identifier(value)


@lru_cache(maxsize=1)
def _load_champion_image_map():
    image_map = {}
    for version in DDRAGON_VERSIONS:
        response = requests.get(
            f"{DDRAGON_BASE_URL}/{version}/data/en_US/tft-champion.json",
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        champions = response.json().get("data", {})

        for champion in champions.values():
            image_name = champion.get("image", {}).get("full")
            if not image_name:
                continue

            image_url = (
                f"{DDRAGON_BASE_URL}/{version}/img/tft-champion/"
                f"{quote(image_name)}"
            )
            champion_details = {
                "name": champion.get("name", ""),
                "image_url": image_url,
            }
            champion_id = champion.get("id", "")
            image_map[_normalize_identifier(champion_id)] = champion_details
            image_map[_variant_identifier(champion_id)] = champion_details
            image_map[_normalize_identifier(champion.get("name", ""))] = champion_details
            if version == "16.22.1":
                image_map[
                    _normalize_identifier(
                        f"TFT18_{champion.get('name', '')}"
                    )
                ] = champion_details
                image_map[
                    _normalize_identifier(_set18_api_alias(champion_id))
                ] = champion_details

    return image_map


def get_unit_details(character_id):
    display_name = re.sub(
        r"^TFT\d+_", "", character_id, flags=re.IGNORECASE
    ).replace("_", " ")
    display_name = re.sub(
        r"(?<=[a-z])(?=[A-Z])", " ", display_name
    )
    image_url = None

    try:
        image_map = _load_champion_image_map()
        champion = image_map.get(_normalize_identifier(character_id))
        champion = champion or image_map.get(
            _unit_identifier(character_id)
        ) or image_map.get(_normalize_identifier(display_name))
        if champion:
            image_url = champion["image_url"]
            if _normalize_identifier(champion["name"]) == _normalize_identifier(
                display_name
            ):
                display_name = champion["name"]
    except (requests.RequestException, KeyError, TypeError, ValueError):
        image_url = None

    return {
        "id": character_id,
        "name": display_name,
        "image_url": image_url,
    }


_get_unit_details = get_unit_details

# Return a placement summary and per-match details for one player.
def analyze_matches(matches, puuid):
    player_matches = []
    for match in matches:
        info = match.get("info", {})
        player = next(
            (
                participant
                for participant in info.get("participants", [])
                if participant.get("puuid") == puuid
            ),
            None,
        )
        if player is None:
            continue

        played_at = info.get("game_datetime")
        player_matches.append(
            {
                "placement": player.get("placement"),
                "level": player.get("level"),
                "round": player.get("last_round"),
                "players_eliminated": player.get("players_eliminated"),
                "played_at": (
                    datetime.fromtimestamp(played_at / 1000).strftime(
                        "%Y-%m-%d %H:%M"
                    )
                    if played_at
                    else "Unknown"
                ),
                "units": [
                    unit.get("character_id")
                    for unit in player.get("units", [])
                    if unit.get("character_id")
                ],
                "unit_details": [
                    get_unit_details(unit["character_id"])
                    for unit in player.get("units", [])
                    if unit.get("character_id")
                ],
            }
        )

    placements = [
        match["placement"]
        for match in player_matches
        if isinstance(match["placement"], (int, float))
    ]
    summary = None
    if placements:
        summary = {
            "matches": len(placements),
            "average_placement": round(sum(placements) / len(placements), 2),
            "top_four_rate": round(
                sum(placement <= 4 for placement in placements)
                / len(placements)
                * 100,
                1,
            ),
            "first_places": sum(placement == 1 for placement in placements),
        }
    return summary, player_matches

