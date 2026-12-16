"""Embedding providers for semantic memory search with free inference endpoints."""

import asyncio
import hashlib
import json
import logging
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class EmbeddingConfig:
    """Configuration for embedding provider."""
    provider: str
    model: str
    dimensions: int
    api_url: str
    api_key: Optional[str] = None
    batch_size: int = 32
    timeout: float = 30.0
    max_retries: int = 3
    cache_enabled: bool = True


class EmbeddingProvider(ABC):
    """Abstract base class for embedding providers."""

    @abstractmethod
    async def embed(self, texts: List[str]) -> List[List[float]]:
        """Generate embeddings for texts."""
        pass

    @abstractmethod
    async def embed_single(self, text: str) -> List[float]:
        """Generate embedding for single text."""
        pass

    @property
    @abstractmethod
    def dimensions(self) -> int:
        """Embedding dimensions."""
        pass

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Model name."""
        pass


class NVIDIAEmbeddingProvider(EmbeddingProvider):
    """NVIDIA Nemotron / NV-Embed models via free inference endpoints."""

    # Free NVIDIA inference endpoints
    ENDPOINTS = {
        "nemotron-3-8b": "https://integrate.api.nvidia.com/v1/embeddings",
        "nv-embed-v2": "https://integrate.api.nvidia.com/v1/embeddings",
        "nvidia/nv-embed-v1": "https://integrate.api.nvidia.com/v1/embeddings",
        "nvidia/nv-embedqa-e5-v5": "https://integrate.api.nvidia.com/v1/embeddings",
    }

    def __init__(self, config: EmbeddingConfig):
        self.config = config
        self.client = httpx.AsyncClient(
            timeout=config.timeout,
            headers={
                "Authorization": f"Bearer {config.api_key or os.getenv('NVIDIA_API_KEY', '')}",
                "Content-Type": "application/json",
            }
        )
        self._cache: Dict[str, List[float]] = {}
        self._embedding_cache: Dict[str, List[float]] = {}

    @property
    def dimensions(self) -> int:
        return self.config.dimensions

    @property
    def model_name(self) -> str:
        return self.config.model

    async def embed(self, texts: List[str]) -> List[List[float]]:
        """Generate embeddings for multiple texts with batching."""
        if not texts:
            return []

        # Check cache
        results = []
        uncached_texts = []
        uncached_indices = []

        for i, text in enumerate(texts):
            cache_key = self._cache_key(text)
            if self.config.cache_enabled and cache_key in self._embedding_cache:
                results.append(self._embedding_cache[cache_key])
            else:
                uncached_texts.append(text)
                uncached_indices.append(i)
                results.append(None)

        # Process uncached texts in batches
        if uncached_texts:
            embeddings = await self._embed_batch(uncached_texts)
            
            for idx, embedding in zip(uncached_indices, embeddings):
                results[idx] = embedding
                if self.config.cache_enabled:
                    cache_key = self._cache_key(uncached_texts[uncached_indices.index(idx)])
                    self._embedding_cache[cache_key] = embedding

        return results

    async def embed_single(self, text: str) -> List[float]:
        """Generate embedding for single text."""
        embeddings = await self.embed([text])
        return embeddings[0] if embeddings else []

    async def _embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Embed a batch of texts via NVIDIA API."""
        url = self.ENDPOINTS.get(self.config.model, self.ENDPOINTS["nv-embed-v2"])
        
        payload = {
            "model": self.config.model,
            "input": texts,
            "encoding_format": "float",
        }

        for attempt in range(self.config.max_retries):
            try:
                response = await self.client.post(url, json=payload)
                response.raise_for_status()
                data = response.json()
                
                embeddings = []
                for item in data.get("data", []):
                    emb = item.get("embedding", [])
                    if len(emb) != self.config.dimensions:
                        # Pad or truncate
                        if len(emb) < self.config.dimensions:
                            emb = emb + [0.0] * (self.config.dimensions - len(emb))
                        else:
                            emb = emb[:self.config.dimensions]
                    embeddings.append(emb)
                
                return embeddings
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:  # Rate limit
                    wait_time = 2 ** attempt
                    logger.warning(f"Rate limited, waiting {wait_time}s")
                    await asyncio.sleep(wait_time)
                    continue
                raise
            except Exception as e:
                logger.error(f"Embedding failed (attempt {attempt + 1}): {e}")
                if attempt == self.config.max_retries - 1:
                    raise
                await asyncio.sleep(1)

        return []

    def _cache_key(self, text: str) -> str:
        """Generate cache key for text."""
        return hashlib.sha256(f"{self.config.model}:{text}".encode()).hexdigest()[:32]

    async def close(self):
        await self.client.aclose()


class HuggingFaceInferenceProvider(EmbeddingProvider):
    """Hugging Face Inference API (free tier) for embeddings."""

    DEFAULT_MODELS = {
        "sentence-transformers/all-MiniLM-L6-v2": 384,
        "sentence-transformers/all-mpnet-base-v2": 768,
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": 384,
        "BAAI/bge-small-en-v1.5": 384,
        "BAAI/bge-base-en-v1.5": 768,
        "BAAI/bge-large-en-v1.5": 1024,
        "intfloat/e5-small-v2": 384,
        "intfloat/e5-base-v2": 768,
        "intfloat/e5-large-v2": 1024,
        "mixedbread-ai/mxbai-embed-large-v1": 1024,
    }

    def __init__(self, config: EmbeddingConfig):
        self.config = config
        self.client = httpx.AsyncClient(
            timeout=config.timeout,
            headers={
                "Authorization": f"Bearer {config.api_key or os.getenv('HF_API_KEY', '')}",
                "Content-Type": "application/json",
            }
        )
        self._embedding_cache: Dict[str, List[float]] = {}

    @property
    def dimensions(self) -> int:
        return self.config.dimensions

    @property
    def model_name(self) -> str:
        return self.config.model

    async def embed(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []

        results = []
        uncached_texts = []
        uncached_indices = []

        for i, text in enumerate(texts):
            cache_key = self._cache_key(text)
            if self.config.cache_enabled and cache_key in self._embedding_cache:
                results.append(self._embedding_cache[cache_key])
            else:
                uncached_texts.append(text)
                uncached_indices.append(i)
                results.append(None)

        if uncached_texts:
            embeddings = await self._embed_batch(uncached_texts)
            
            for idx, embedding in zip(uncached_indices, embeddings):
                results[idx] = embedding
                if self.config.cache_enabled:
                    cache_key = self._cache_key(uncached_texts[uncached_indices.index(idx)])
                    self._embedding_cache[cache_key] = embedding

        return results

    async def embed_single(self, text: str) -> List[float]:
        embeddings = await self.embed([text])
        return embeddings[0] if embeddings else []

    async def _embed_batch(self, texts: List[str]) -> List[List[float]]:
        url = f"https://api-inference.huggingface.co/pipeline/feature-extraction/{self.config.model}"
        
        payload = {
            "inputs": texts,
            "options": {"wait_for_model": True},
        }

        for attempt in range(self.config.max_retries):
            try:
                response = await self.client.post(url, json=payload)
                response.raise_for_status()
                data = response.json()
                
                # HF returns list of lists
                embeddings = []
                for emb in data:
                    if isinstance(emb[0], list):  # Multiple tokens, average them
                        emb = np.mean(emb, axis=0).tolist()
                    if len(emb) != self.config.dimensions:
                        if len(emb) < self.config.dimensions:
                            emb = emb + [0.0] * (self.config.dimensions - len(emb))
                        else:
                            emb = emb[:self.config.dimensions]
                    embeddings.append(emb)
                
                return embeddings
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    wait_time = 2 ** attempt
                    await asyncio.sleep(wait_time)
                    continue
                if e.response.status_code == 503:  # Model loading
                    await asyncio.sleep(10)
                    continue
                raise
            except Exception as e:
                logger.error(f"HF embedding failed: {e}")
                if attempt == self.config.max_retries - 1:
                    raise
                await asyncio.sleep(1)

        return []

    def _cache_key(self, text: str) -> str:
        return hashlib.sha256(f"{self.config.model}:{text}".encode()).hexdigest()[:32]

    async def close(self):
        await self.client.aclose()


class LocalONNXProvider(EmbeddingProvider):
    """Local ONNX Runtime embedding provider (no API key needed)."""

    def __init__(self, config: EmbeddingConfig):
        self.config = config
        self._session = None
        self._tokenizer = None
        self._embedding_cache: Dict[str, List[float]] = {}
        self._initialized = False

    @property
    def dimensions(self) -> int:
        return self.config.dimensions

    @property
    def model_name(self) -> str:
        return self.config.model

    async def _initialize(self):
        """Lazy initialization of ONNX session."""
        if self._initialized:
            return
        
        try:
            import onnxruntime as ort
            from transformers import AutoTokenizer
            
            # Download model if needed
            model_path = self.config.model
            if not os.path.exists(model_path):
                # Use optimum to export
                from optimum.onnxruntime import ORTModelForFeatureExtraction
                model = ORTModelForFeatureExtraction.from_pretrained(
                    self.config.model,
                    export=True
                )
                tokenizer = AutoTokenizer.from_pretrained(self.config.model)
                model.save_pretrained(model_path)
                tokenizer.save_pretrained(model_path)
            
            self._tokenizer = AutoTokenizer.from_pretrained(model_path)
            self._session = ort.InferenceSession(
                os.path.join(model_path, "model.onnx"),
                providers=['CPUExecutionProvider']
            )
            self._initialized = True
        except Exception as e:
            logger.error(f"Failed to initialize ONNX provider: {e}")
            raise

    async def embed(self, texts: List[str]) -> List[List[float]]:
        await self._initialize()
        
        if not texts:
            return []

        results = []
        uncached_texts = []
        uncached_indices = []

        for i, text in enumerate(texts):
            cache_key = self._cache_key(text)
            if self.config.cache_enabled and cache_key in self._embedding_cache:
                results.append(self._embedding_cache[cache_key])
            else:
                uncached_texts.append(text)
                uncached_indices.append(i)
                results.append(None)

        if uncached_texts:
            embeddings = await self._embed_batch(uncached_texts)
            
            for idx, embedding in zip(uncached_indices, embeddings):
                results[idx] = embedding
                if self.config.cache_enabled:
                    cache_key = self._cache_key(uncached_texts[uncached_indices.index(idx)])
                    self._embedding_cache[cache_key] = embedding

        return results

    async def embed_single(self, text: str) -> List[float]:
        embeddings = await self.embed([text])
        return embeddings[0] if embeddings else []

    async def _embed_batch(self, texts: List[str]) -> List[List[float]]:
        if not self._tokenizer or not self._session:
            await self._initialize()

        # Tokenize
        inputs = self._tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=512,
            return_tensors="np"
        )

        # Run inference
        outputs = self._session.run(None, {
            "input_ids": inputs["input_ids"],
            "attention_mask": inputs["attention_mask"],
        })

        # Mean pooling
        embeddings = outputs[0]  # [batch, seq_len, hidden]
        attention_mask = inputs["attention_mask"]
        
        # Mean pooling
        masked_embeddings = embeddings * attention_mask[:, :, np.newaxis]
        summed = np.sum(masked_embeddings, axis=1)
        counts = np.sum(attention_mask, axis=1, keepdims=True)
        pooled = summed / np.maximum(counts, 1e-9)
        
        # Normalize
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        normalized = pooled / np.maximum(norms, 1e-9)

        return normalized.tolist()

    def _cache_key(self, text: str) -> str:
        return hashlib.sha256(f"{self.config.model}:{text}".encode()).hexdigest()[:32]

    async def close(self):
        pass


class EmbeddingManager:
    """Manages multiple embedding providers with fallback."""

    def __init__(self):
        self.providers: Dict[str, EmbeddingProvider] = {}
        self.default_provider: Optional[str] = None

    def add_provider(self, name: str, provider: EmbeddingProvider, is_default: bool = False):
        self.providers[name] = provider
        if is_default or self.default_provider is None:
            self.default_provider = name

    def get_provider(self, name: Optional[str] = None) -> Optional[EmbeddingProvider]:
        name = name or self.default_provider
        return self.providers.get(name)

    async def embed(self, texts: List[str], provider: Optional[str] = None) -> List[List[float]]:
        provider = provider or self.default_provider
        if not provider or provider not in self.providers:
            raise ValueError(f"Provider not found: {provider}")
        return await self.providers[provider].embed(texts)

    async def embed_single(self, text: str, provider: Optional[str] = None) -> List[float]:
        provider = provider or self.default_provider
        if not provider or provider not in self.providers:
            raise ValueError(f"Provider not found: {provider}")
        return await self.providers[provider].embed_single(text)

    async def close_all(self):
        for provider in self.providers.values():
            await provider.close()


def create_embedding_manager() -> EmbeddingManager:
    """Create embedding manager with available free providers."""
    manager = EmbeddingManager()

    # NVIDIA (free inference API)
    nvidia_key = os.getenv("NVIDIA_API_KEY")
    if nvidia_key:
        nvidia_config = EmbeddingConfig(
            provider="nvidia",
            model="nvidia/nv-embedqa-e5-v5",
            dimensions=1024,
            api_url="https://integrate.api.nvidia.com/v1/embeddings",
            api_key=nvidia_key,
            batch_size=32,
        )
        manager.add_provider("nvidia", NVIDIAEmbeddingProvider(nvidia_config), is_default=True)

    # Hugging Face (free tier)
    hf_key = os.getenv("HF_API_KEY")
    if hf_key:
        hf_config = EmbeddingConfig(
            provider="huggingface",
            model="BAAI/bge-small-en-v1.5",
            dimensions=384,
            api_url="https://api-inference.huggingface.co",
            api_key=hf_key,
            batch_size=32,
        )
        manager.add_provider("huggingface", HuggingFaceInferenceProvider(hf_config))

    # Local ONNX (no API key needed)
    try:
        import onnxruntime
        onnx_config = EmbeddingConfig(
            provider="onnx",
            model="sentence-transformers/all-MiniLM-L6-v2",
            dimensions=384,
            api_url="local",
            batch_size=32,
        )
        manager.add_provider("onnx", LocalONNXProvider(onnx_config))
    except ImportError:
        pass

    return manager


# Global embedding manager
embedding_manager = create_embedding_manager()
