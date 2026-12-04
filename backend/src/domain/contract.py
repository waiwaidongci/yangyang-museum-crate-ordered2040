"""Input contract for 巡展空箱缓冲填料预配."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-museum-crate-ordered'
TITLE = '巡展空箱缓冲填料预配'
METHOD = '比例优势有序 Logistic 分类'
TEAM = '溏石巡回展四人空箱运输交接台'
WORKFLOW = '来自各地展点的可复用空箱先过模拟装载台，用等重配块做压缩和空余量记录。过去按箱型领统一厚度，一些薄垫回站重领，临界箱直接下发又缺少试垫依据。'
DOWNSTREAM = '向空箱装配台交接三档厚度建议和级别概率，按提箱倒计时分派整箱试垫与领料。'
RESOURCE = 'touring-empty-crate-tests'
SAMPLE_FILE = 'tangshi-empty-crate-calibration-C42.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    depot: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    foam_channel: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    gap_mm: float = Field(ge=0, le=110)
    deflection_mm: float = Field(ge=0, le=24)
    vibration_mm: float = Field(ge=0, le=15)
    fixture_load_kg: float = Field(ge=0, le=140)
    pickup_hours: float = Field(ge=0, le=96)
    observed: int = Field(ge=0, le=1)
    validated_tier: int = Field(ge=0, le=3)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    confidence_floor: float = Field(0.47, ge=0.4, le=0.85)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows


RULE = {"metric": 'holdout_crate_ranked_probability_score', "operator": '<=', "threshold": 0.19,
        "success_action": 'assign_empty_crate_liner_installation', "fallback_action": 'repeat_empty_crate_fit_tests'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
