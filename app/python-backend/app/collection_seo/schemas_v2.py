"""Request models for the chat-pipeline collection endpoint (/collection-seo/propose-v2)."""
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from .schemas import CollectionIn, ProductIn


class MediaIn(BaseModel):
    mediaId: str
    url: str = ""
    alt: str = ""
    position: int = 1


class CategoryIn(BaseModel):
    id: str = ""
    name: str = ""
    fullName: str = ""


class ProductInV2(ProductIn):
    media: List[MediaIn] = Field(default_factory=list)
    hasImages: bool = False
    category: Optional[CategoryIn] = None
    categoryCandidates: List[CategoryIn] = Field(default_factory=list)
    categoryCandidatesError: str = ""


class ProposeRequestV2(BaseModel):
    shop: str
    applicationId: Optional[str] = None
    clientRequestId: Optional[str] = None
    collections: List[CollectionIn] = Field(default_factory=list)
    collectionFields: List[str] = Field(default_factory=list)
    products: List[ProductInV2] = Field(default_factory=list)
    productFields: List[str] = Field(default_factory=list)
    retryFieldsByProduct: Optional[Dict[str, List[str]]] = None
    onlyMissing: bool = True
    fillWeak: bool = True
    instructions: str = ""