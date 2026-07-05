"""routes/web.py — Mixtape web UI"""

from flask import Blueprint, render_template, request
from app import db
from models import User
from services.search_service import search_songs
from services.feed_service import get_friends_listening_now
from services.notification_service import get_notifications
from services.playlist_service import get_user_playlists, get_playlist_songs
from services.streak_service import get_streak

web_bp = Blueprint("web", __name__)

DEFAULT_USERNAME = "nova"


def _get_current_user():
    return User.query.filter_by(username=DEFAULT_USERNAME).first()


@web_bp.route("/")
def home():
    user = _get_current_user()
    if not user:
        return render_template("index.html", user=None)

    query = request.args.get("q", "").strip()
    search_results = search_songs(query) if query else []

    playlists = get_user_playlists(user.id)
    playlist_details = []
    for pl in playlists:
        songs = get_playlist_songs(pl["id"])
        playlist_details.append({**pl, "songs": songs, "song_count": len(songs)})

    return render_template(
        "index.html",
        user=user.to_dict(),
        streak=get_streak(user.id),
        query=query,
        search_results=search_results,
        listening_now=get_friends_listening_now(user.id),
        notifications=get_notifications(user.id)[:8],
        playlists=playlist_details,
    )
