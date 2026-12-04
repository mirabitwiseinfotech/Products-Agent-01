"""Request models for the collection SEO API."""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class CollectionIn(BaseModel):
    id: str
    title: str = ""
    handle: str = ""
    descriptionHtml: str = ""
    seoTitle: str = ""
    seoDescription: str = ""
    productTitles: List[str] = Field(default_factory=list)


class ProductIn(BaseModel):
    id: str
    title: str = ""
    handle: str = ""
    descriptionHtml: str = ""
    seoTitle: str = ""
    seoDescription: str = ""
    tags: List[str] = Field(default_factory=list)
    productType: str = ""
    vendor: str = ""
    imageMediaId: Optional[str] = None
    imageAlt: str = ""
    collectionIds: List[str] = Field(default_factory=list)
    collectionTitles: List[str] = Field(default_factory=list)


class ProposeRequest(BaseModel):
    shop: str
    collections: List[CollectionIn] = Field(default_factory=list)
    collectionFields: List[str] = Field(default_factory=list)
    products: List[ProductIn] = Field(default_factory=list)
    productFields: List[str] = Field(default_factory=list)
    onlyMissing: bool = True
    fillWeak: bool = True            # with onlyMissing: also treat weak text (too short, generic, bad length) as needing work
    instructions: str = ""


class AuditCreate(BaseModel):
    shop: str
    collection_id: str
    collection_title: str = ""
    collection_handle: str = ""
    batch_id: str = ""
    items: List[Dict[str, Any]] = Field(default_factory=list)


class RestorationUpdate(BaseModel):
    shop: str
    status: str                      # restored | partial | failed
    results: List[Dict[str, Any]] = Field(default_factory=list)
