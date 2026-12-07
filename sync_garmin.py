import datetime
import json
import os
import tempfile
from typing import Any, Callable

from garminconnect import Garmin
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload


def safe_call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Esegue una chiamata API Garmin catturando eventuali errori senza bloccare lo script."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        return {"_error": str(exc)}


def init_garmin() -> Garmin:
    """Autentica su Garmin Connect usando token salvati (se presenti) o credenziali."""
    email = os.environ["GARMIN_EMAIL"]
    password = os.environ["GARMIN_PASSWORD"]
    token_json = os.environ.get("GARMIN_TOKENS_JSON", "").strip()

    api = Garmin(email=email, password=password)

    if token_json:
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                token_path = os.path.join(tmpdir, "garmin_tokens.json")
                with open(token_path, "w", encoding="utf-8") as f:
                    f.write(token_json)
                api.login(tokenstore=token_path)
                return api
        except Exception as exc:
            print(f"Token non validi o scaduti ({exc}), procedo con login diretto...")

    api.login()
    return api


def collect_daily_metrics(api: Garmin, date_str: str) -> dict[str, Any]:
    """Raccoglie tutte le metriche fisiologiche e di recupero per una specifica data (YYYY-MM-DD)."""
    return {
        "date": date_str,
        "user_summary": safe_call(api.get_user_summary, date_str),
        "stats": safe_call(api.get_stats, date_str),
        "heart_rates": safe_call(api.get_heart_rates, date_str),
        "rhr_day": safe_call(api.get_rhr_day, date_str),
        "hrv_data": safe_call(api.get_hrv_data, date_str),
        "sleep_data": safe_call(api.get_sleep_data, date_str),
        "stress_data": safe_call(api.get_stress_data, date_str),
        "all_day_stress": safe_call(api.get_all_day_stress, date_str),
        "body_battery": safe_call(api.get_body_battery, date_str, date_str),
        "body_battery_events": safe_call(api.get_body_battery_events, date_str),
        "respiration_data": safe_call(api.get_respiration_data, date_str),
        "spo2_data": safe_call(api.get_spo2_data, date_str),
        "steps_data": safe_call(api.get_steps_data, date_str),
        "floors": safe_call(api.get_floors, date_str),
        "intensity_minutes": safe_call(api.get_intensity_minutes_data, date_str),
        "training_readiness": safe_call(api.get_training_readiness, date_str),
        "morning_training_readiness": safe_call(api.get_morning_training_readiness, date_str),
        "training_status": safe_call(api.get_training_status, date_str),
        "endurance_score": safe_call(api.get_endurance_score, date_str, date_str),
        "hill_score": safe_call(api.get_hill_score, date_str, date_str),
        "hydration_data": safe_call(api.get_hydration_data, date_str),
        "weigh_ins": safe_call(api.get_daily_weigh_ins, date_str),
        "body_composition": safe_call(api.get_body_composition, date_str, date_str),
    }


def collect_activities(api: Garmin, limit: int = 10) -> list[dict[str, Any]]:
    """Scarica le ultime attività con dettagli completi, split, meteo e zone cardio."""
    activities_raw = safe_call(api.get_activities, 0, limit)
    if not isinstance(activities_raw, list):
        return [{"_error": activities_raw}]

    detailed_activities: list[dict[str, Any]] = []
    for act in activities_raw:
        act_id = act.get("activityId")
        entry: dict[str, Any] = {"summary": act}
        if act_id:
            entry["details"] = safe_call(api.get_activity, act_id)
            entry["splits"] = safe_call(api.get_activity_splits, act_id)
            entry["typed_splits"] = safe_call(api.get_activity_typed_splits, act_id)
            entry["split_summaries"] = safe_call(api.get_activity_split_summaries, act_id)
            entry["hr_in_timezones"] = safe_call(api.get_activity_hr_in_timezones, act_id)
            entry["power_in_timezones"] = safe_call(api.get_activity_power_in_timezones, act_id)
            entry["weather"] = safe_call(api.get_activity_weather, act_id)
            entry["exercise_sets"] = safe_call(api.get_activity_exercise_sets, act_id)
        detailed_activities.append(entry)

    return detailed_activities


def get_drive_service():
    """Inizializza il client Google Drive tramite credenziali OAuth utente."""
    credentials = Credentials(
        token=None,
        refresh_token=os.environ["GDRIVE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GDRIVE_CLIENT_ID"],
        client_secret=os.environ["GDRIVE_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/drive.file"],
    )
    return build("drive", "v3", credentials=credentials)


def upsert_file_to_drive(service, folder_id: str, filename: str, local_path: str) -> str:
    """Crea o aggiorna (sovrascrivendo) un file JSON nella cartella Google Drive target."""
    query = (
        f"name = '{filename}' and "
        f"'{folder_id}' in parents and "
        "trashed = false"
    )
    results = service.files().list(q=query, fields="files(id, name)").execute()
    existing_files = results.get("files", [])

    media = MediaFileUpload(local_path, mimetype="application/json", resumable=True)

    if existing_files:
        file_id = existing_files[0]["id"]
        updated = (
            service.files()
            .update(fileId=file_id, media_body=media, fields="id")
            .execute()
        )
        return updated["id"]

    file_metadata = {
        "name": filename,
        "parents": [folder_id],
    }
    created = (
        service.files()
        .create(body=file_metadata, media_body=media, fields="id")
        .execute()
    )
    return created["id"]


def main() -> None:
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today = datetime.date.today()
    yesterday = today - datetime.timedelta(days=1)

    today_str = today.isoformat()
    yesterday_str = yesterday.isoformat()

    print("Connessione a Garmin Connect...")
    api = init_garmin()

    print(f"Estrazione dati per {yesterday_str} (completo) e {today_str} (parziale)...")
    payload: dict[str, Any] = {
        "exported_at_utc": now_utc.isoformat(),
        "profile": {
            "full_name": safe_call(api.get_full_name),
            "unit_system": safe_call(api.get_unit_system),
            "user_profile": safe_call(api.get_user_profile),
            "max_metrics": safe_call(api.get_max_metrics, today_str),
            "race_predictions": safe_call(api.get_race_predictions),
            "personal_records": safe_call(api.get_personal_record),
            "devices": safe_call(api.get_devices),
        },
        "yesterday": collect_daily_metrics(api, yesterday_str),
        "today": collect_daily_metrics(api, today_str),
        "recent_activities": collect_activities(api, limit=10),
    }

    daily_filename = f"garmin_{yesterday_str}.json"
    latest_filename = "latest_garmin.json"

    with open(daily_filename, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    with open(latest_filename, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    folder_id = os.environ["GDRIVE_FOLDER_ID"]
    print("Caricamento su Google Drive...")
    drive_service = get_drive_service()

    id_daily = upsert_file_to_drive(drive_service, folder_id, daily_filename, daily_filename)
    id_latest = upsert_file_to_drive(drive_service, folder_id, latest_filename, latest_filename)

    print(f"Completato! Caricati {daily_filename} ({id_daily}) e {latest_filename} ({id_latest}).")


if __name__ == "__main__":
    main()
