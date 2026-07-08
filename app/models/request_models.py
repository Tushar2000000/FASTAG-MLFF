from pydantic import BaseModel
from typing import Optional


class MLFFRequest(BaseModel):

    fastag_number: Optional[str] = None

    image_path: Optional[str] = None