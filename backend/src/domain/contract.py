"""Input contract for 活字版房工艺编码."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-typecase-hash'
TITLE = '活字版房工艺编码'
METHOD = '交叉特征与带符号哈希'
TEAM = '白鹤凸版印务社排字房'
WORKFLOW = '各版房沿用自己的铅字字盘、铸字来源和垫版代号。旧字盘换号会扩张稀疏字典，跨班次统计难以接续，碰撞又会掩盖罕见工艺。'
DOWNSTREAM = '向印前估时工序提交铸字来源与字盘的交叉槽位、可版本化的稀疏编码和待核共享槽位。'
RESOURCE = 'typecase-ledgers'
SAMPLE_FILE = 'typecase-line-04.csv'
MIN_ROWS = 35


PRIMARY_OUTPUT = 'caster_case_slot'


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    caster_code: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    case_code: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    make_ready: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    letter_count: int = Field(ge=1, le=900)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    buckets: int = Field(384, ge=16, le=512)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
