"""Generate toxicity summary reports (CSV files) for the dashboard."""
from __future__ import annotations

import os
import sqlite3

import numpy as np
import pandas as pd
from scipy import stats

import config


def load_frames() -> pd.DataFrame:
    """Load comments and video metadata from the project's SQLite database."""
    with sqlite3.connect(config.DB_PATH) as connection:
        comments = pd.read_sql_query("SELECT * FROM comments", connection)
        videos = pd.read_sql_query("SELECT * FROM videos", connection)

    if comments.empty:
        raise ValueError(f"No comments found in database: {config.DB_PATH}")

    video_columns = [
        column for column in ("video_id", "channel", "view_count", "video_title")
        if column in videos.columns
    ]
    if "video_id" not in video_columns:
        raise ValueError("The videos table must contain a video_id column.")

    return comments.merge(
        videos[video_columns].drop_duplicates("video_id"),
        on="video_id",
        how="left",
        suffixes=("", "_video"),
    )


def by_channel(df: pd.DataFrame) -> pd.DataFrame:
    """Summarize comment counts and toxicity rate for each channel."""
    if "channel" not in df.columns:
        return pd.DataFrame(
            columns=["comments", "toxic", "mean_toxicity", "median_views", "toxicity_rate"]
        )

    work = df.copy()
    work["is_toxic"] = pd.to_numeric(work["is_toxic"], errors="coerce").fillna(0)
    if "toxicity_score" in work:
        work["toxicity_score"] = pd.to_numeric(work["toxicity_score"], errors="coerce")
    if "view_count" in work:
        work["view_count"] = pd.to_numeric(work["view_count"], errors="coerce")
    else:
        work["view_count"] = np.nan

    result = (
        work.dropna(subset=["channel"])
        .groupby("channel")
        .agg(
            comments=("is_toxic", "size"),
            toxic=("is_toxic", "sum"),
            mean_toxicity=("toxicity_score", "mean"),
            median_views=("view_count", "median"),
        )
    )
    result["toxicity_rate"] = result["toxic"] / result["comments"]
    return result.sort_values("toxicity_rate", ascending=False).round(6)


def by_topic(df: pd.DataFrame) -> pd.DataFrame:
    """Summarize toxicity by topic; omit groups with fewer than five comments."""
    if not {"topic", "is_toxic"}.issubset(df.columns):
        return pd.DataFrame(columns=["comments", "toxic", "toxicity_rate"])

    work = df[["topic", "is_toxic"]].copy()
    work["is_toxic"] = pd.to_numeric(work["is_toxic"], errors="coerce").fillna(0)
    result = (
        work.dropna(subset=["topic"])
        .groupby("topic")
        .agg(comments=("is_toxic", "size"), toxic=("is_toxic", "sum"))
    )
    result["toxicity_rate"] = result["toxic"] / result["comments"]
    result = result[result["comments"] >= 5]
    return result.sort_values("toxicity_rate", ascending=False).round(6)


def toxicity_vs_views(df: pd.DataFrame):
    """Calculate Spearman correlations using valid, non-negative view counts."""
    needed = {"video_id", "channel", "view_count", "is_toxic", "toxicity_score"}
    if not needed.issubset(df.columns):
        return {}, pd.DataFrame()

    work = df.copy()
    for column in ("view_count", "is_toxic", "toxicity_score"):
        work[column] = pd.to_numeric(work[column], errors="coerce")
    work = work.dropna(subset=["video_id", "channel", "view_count", "is_toxic"])
    work = work[work["view_count"] >= 0]

    per_video = (
        work.groupby(["video_id", "channel"], dropna=True)
        .agg(
            view_count=("view_count", "first"),
            toxicity_rate=("is_toxic", "mean"),
            n_comments=("is_toxic", "size"),
            **({"video_title": ("video_title", "first")} if "video_title" in work.columns else {}),
        )
        .reset_index()
    )
    qualified = per_video[per_video["n_comments"] >= 10]
    results = {}

    if len(qualified) >= 3 and qualified["toxicity_rate"].nunique() > 1:
        rho, p_value = stats.spearmanr(
            np.log1p(qualified["view_count"]),
            qualified["toxicity_rate"],
            nan_policy="omit",
        )
        if np.isfinite(rho) and np.isfinite(p_value):
            results["video_level"] = {
                "spearman_rho": round(float(rho), 3),
                "p_value": round(float(p_value), 4),
                "n_videos": int(len(qualified)),
            }

    comment_data = work.dropna(subset=["toxicity_score"])
    if (
        len(comment_data) >= 3
        and comment_data["toxicity_score"].nunique() > 1
        and comment_data["view_count"].nunique() > 1
    ):
        rho, p_value = stats.spearmanr(
            np.log1p(comment_data["view_count"]),
            comment_data["toxicity_score"],
            nan_policy="omit",
        )
        if np.isfinite(rho) and np.isfinite(p_value):
            results["comment_level"] = {
                "spearman_rho": round(float(rho), 3),
                "p_value": round(float(p_value), 4),
                "n_comments": int(len(comment_data)),
            }

    return results, per_video


def run() -> None:
    df = load_frames()
    channel_report = by_channel(df)
    topic_report = by_topic(df)
    results, per_video = toxicity_vs_views(df)

    os.makedirs(config.REPORT_DIR, exist_ok=True)
    channel_report.to_csv(os.path.join(config.REPORT_DIR, "by_channel.csv"))
    topic_report.to_csv(os.path.join(config.REPORT_DIR, "by_topic.csv"))
    pd.DataFrame(results).T.to_csv(
        os.path.join(config.REPORT_DIR, "toxicity_vs_views.csv"), index_label="level"
    )
    per_video.to_csv(os.path.join(config.REPORT_DIR, "per_video.csv"), index=False)

    print("\n=== TOXICITY BY CHANNEL ===\n", channel_report)
    print("\n=== TOXICITY BY TOPIC ===\n", topic_report.head(10))
    print("\n=== TOXICITY VS. VIEWS ===\n", pd.DataFrame(results).T)
    print(f"\nEDA reports written to {config.REPORT_DIR}")


if __name__ == "__main__":
    run()