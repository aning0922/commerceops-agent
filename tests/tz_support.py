"""从运行时 tzdata 派生“本地午夜回拨”样本；tzdata 漂移时显式失败而不是跳过。"""

import zoneinfo
from datetime import UTC, date, datetime, time, timedelta
from importlib import metadata

CANDIDATE_ZONES = ("Atlantic/Azores", "America/Havana")
SCAN_YEARS_BACK = 5
SCAN_YEARS_FORWARD = 9


def local_time(zone_name: str, day: date, clock: time, fold: int = 0) -> datetime:
    """本地墙钟时间转 UTC；fold=0 为回拨前的首次出现。"""
    zone = zoneinfo.ZoneInfo(zone_name)
    return datetime.combine(day, clock, tzinfo=zone).replace(fold=fold).astimezone(UTC)


def midnight_fold() -> tuple[str, date]:
    """返回当前 tzdata 下本地午夜回拨（fold）的候选时区与日期。

    只认回拨：首次偏移必须大于第二次偏移。春季跳钟造成的缺失午夜是 gap，不算 fold。
    扫描当前年前后若干年；若候选都不再出现回拨，测试应以明确信息失败，不能 skip/xfail。
    """
    current_year = datetime.now(UTC).year
    first_year = current_year - SCAN_YEARS_BACK
    end = date(current_year + SCAN_YEARS_FORWARD + 1, 1, 1)
    for zone_name in CANDIDATE_ZONES:
        try:
            zone = zoneinfo.ZoneInfo(zone_name)
        except zoneinfo.ZoneInfoNotFoundError:
            continue
        day = date(first_year, 1, 1)
        while day < end:
            early = datetime.combine(day, time.min, tzinfo=zone)
            first_offset = early.utcoffset()
            second_offset = early.replace(fold=1).utcoffset()
            if (
                first_offset is not None
                and second_offset is not None
                and first_offset > second_offset
            ):
                return zone_name, day
            day += timedelta(days=1)
    raise AssertionError(
        "运行时 tzdata 中找不到候选时区的本地午夜回拨："
        f"候选 {list(CANDIDATE_ZONES)}，扫描 {first_year}-01-01 至 {end.isoformat()}，"
        f"tzdata={_tzdata_source()}。"
        "该测试验证 complete_days 按日期构造 fold=0 的首次午夜；"
        "请更新候选时区/年份或 tzdata 后重跑，不要跳过此测试。"
    )


def _tzdata_source() -> str:
    try:
        return f"tzdata {metadata.version('tzdata')}"
    except metadata.PackageNotFoundError:
        return f"system zoneinfo {zoneinfo.TZPATH}"
