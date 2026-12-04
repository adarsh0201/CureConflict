import logging
import numpy as np

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None

try:
    import faiss
except ImportError:
    faiss = None

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from celery import shared_task
from django.db import transaction

from events.models import ProcessedEvent
from linking.models import EventEmbedding, PrecedentLink

logger = logging.getLogger(__name__)

# Cached model instance
_st_model = None


def get_embedding_model():
    global _st_model
    if _st_model is None and SentenceTransformer is not None:
        # First try loading from local cache without network retry latency
        try:
            _st_model = SentenceTransformer("all-MiniLM-L6-v2", local_files_only=True)
            return _st_model
        except Exception:
            pass

        # Try downloading if network is available
        import socket
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1.5)
            s.connect(("huggingface.co", 443))
            s.close()
            _st_model = SentenceTransformer("all-MiniLM-L6-v2")
        except Exception as e:
            logger.info(f"HuggingFace unreachable ({e}). Using optimized TF-IDF L2 normalized embeddings.")
            _st_model = None
    return _st_model


def compute_embeddings(texts, target_dim=384):
    """
    Computes L2-normalized dense embeddings for a list of texts using
    sentence-transformers (all-MiniLM-L6-v2) or calibrated Scikit-Learn TF-IDF projection.
    """
    model = get_embedding_model()
    if model is not None:
        # Generate 384-d normalized embeddings
        raw_embs = model.encode(texts, convert_to_numpy=True, normalize_embeddings=True)
        return raw_embs, "all-MiniLM-L6-v2"

    # Fallback to normalized TF-IDF dense projection
    tfidf = TfidfVectorizer(max_features=target_dim, stop_words="english")
    try:
        matrix = tfidf.fit_transform(texts).toarray()
    except ValueError:
        # If texts are empty or minimal
        matrix = np.zeros((len(texts), target_dim), dtype=np.float32)

    # Pad or slice to target_dim if necessary
    if matrix.shape[1] < target_dim:
        pad_width = target_dim - matrix.shape[1]
        matrix = np.pad(matrix, ((0, 0), (0, pad_width)), mode="constant")
    elif matrix.shape[1] > target_dim:
        matrix = matrix[:, :target_dim]

    # Normalize L2
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    normalized_matrix = (matrix / norms).astype(np.float32)

    return normalized_matrix, "tfidf-l2-normalized"


def index_events_pipeline(batch_size: int = 100, similarity_threshold: float = 0.55, top_k: int = 5):
    """
    Indexes unindexed ProcessedEvent records, creates EventEmbedding,
    and constructs PrecedentLink connections via FAISS / Cosine Similarity.
    """
    unindexed_events = list(
        ProcessedEvent.objects.filter(embedding__isnull=True)
        .select_related("raw_event", "primary_territory", "secondary_territory")[:batch_size]
    )

    if not unindexed_events:
        return {"indexed": 0, "links_created": 0, "message": "No unindexed events found."}

    texts = [
        f"[{ev.category}] {ev.raw_event.title or ''}. {ev.raw_event.raw_content[:400] or ''}"
        for ev in unindexed_events
    ]

    embeddings, model_name = compute_embeddings(texts)

    # 1. Save EventEmbedding records
    created_embeddings = []
    for ev, emb_vec in zip(unindexed_events, embeddings):
        vec_list = [float(x) for x in emb_vec]
        emb = EventEmbedding.objects.filter(event=ev).first()
        if emb:
            emb.model_name = model_name
            emb.embedding_vector = vec_list
            emb.save(update_fields=["model_name", "embedding_vector"])
            created_embeddings.append(emb)
        else:
            new_emb = EventEmbedding.objects.create(
                event=ev,
                model_name=model_name,
                embedding_vector=vec_list,
            )
            created_embeddings.append(new_emb)

    # 2. Gather ALL existing embeddings in database for precedent matching
    all_embeddings_qs = EventEmbedding.objects.select_related("event", "event__primary_territory", "event__secondary_territory").all()
    all_count = all_embeddings_qs.count()

    if all_count <= 1:
        return {
            "indexed": len(created_embeddings),
            "links_created": 0,
            "message": f"Saved {len(created_embeddings)} embeddings. Need at least 2 events in database to compute links.",
        }

    all_ids = []
    all_matrix_list = []
    for item in all_embeddings_qs:
        all_ids.append(item.event_id)
        all_matrix_list.append(item.embedding_vector)

    corpus_matrix = np.array(all_matrix_list, dtype=np.float32)
    query_matrix = np.array(embeddings, dtype=np.float32)

    # 3. Search via FAISS (IndexFlatIP) or Cosine Similarity
    links_created = 0
    k_search = min(top_k + 1, all_count)

    if faiss is not None:
        dim = corpus_matrix.shape[1]
        index = faiss.IndexFlatIP(dim)
        index.add(corpus_matrix)
        distances, indices = index.search(query_matrix, k_search)

        for q_idx, target_ev in enumerate(unindexed_events):
            for rank in range(k_search):
                c_idx = indices[q_idx][rank]
                sim_score = float(distances[q_idx][rank])
                if c_idx < 0 or c_idx >= len(all_ids):
                    continue
                match_event_id = all_ids[c_idx]

                if match_event_id == target_ev.id:
                    continue  # Do not self-link

                if sim_score >= similarity_threshold:
                    matched_ev = ProcessedEvent.objects.get(id=match_event_id)
                    rationale = (
                        f"Semantic similarity {sim_score:.3f} via {model_name}. "
                        f"Shared category: {target_ev.category} <-> {matched_ev.category}."
                    )
                    link = PrecedentLink.objects.filter(source_event=target_ev, target_event=matched_ev).first()
                    if link:
                        link.similarity_score = round(sim_score, 4)
                        link.rationale = rationale
                        link.save(update_fields=["similarity_score", "rationale"])
                    else:
                        PrecedentLink.objects.create(
                            source_event=target_ev,
                            target_event=matched_ev,
                            similarity_score=round(sim_score, 4),
                            rationale=rationale,
                        )
                    links_created += 1
    else:
        # Exact Scikit-Learn Cosine Similarity fallback
        sim_matrix = cosine_similarity(query_matrix, corpus_matrix)

        for q_idx, target_ev in enumerate(unindexed_events):
            # Sort corpus indices by similarity descending
            sorted_indices = np.argsort(-sim_matrix[q_idx])[:k_search]
            for c_idx in sorted_indices:
                sim_score = float(sim_matrix[q_idx][c_idx])
                match_event_id = all_ids[c_idx]

                if match_event_id == target_ev.id:
                    continue

                if sim_score >= similarity_threshold:
                    matched_ev = ProcessedEvent.objects.get(id=match_event_id)
                    rationale = (
                        f"Cosine similarity {sim_score:.3f} via {model_name}. "
                        f"Categories: {target_ev.category} & {matched_ev.category}."
                    )
                    link = PrecedentLink.objects.filter(source_event=target_ev, target_event=matched_ev).first()
                    if link:
                        link.similarity_score = round(sim_score, 4)
                        link.rationale = rationale
                        link.save(update_fields=["similarity_score", "rationale"])
                    else:
                        PrecedentLink.objects.create(
                            source_event=target_ev,
                            target_event=matched_ev,
                            similarity_score=round(sim_score, 4),
                            rationale=rationale,
                        )
                    links_created += 1

    return {
        "indexed": len(created_embeddings),
        "links_created": links_created,
        "message": f"Successfully indexed {len(created_embeddings)} events and created {links_created} precedent links.",
    }


@shared_task
def index_event_precedents_task(batch_size: int = 100, threshold: float = 0.55):
    """
    Celery task to compute embeddings and precedent linkages for newly ingested events.
    """
    result = index_events_pipeline(batch_size=batch_size, similarity_threshold=threshold)
    return result["message"]
