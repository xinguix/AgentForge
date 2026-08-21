"""
Rerank 重排模版
作用： 向量召回（粗排）之后，用BGE Reranker 对候选块做二次精排
原理： cross-encoder 把 query 和每个候选块拼成一对输入，让模型直接判断相关性
"""
from typing import Any, Dict, List
from FlagEmbedding import FlagReranker

#全局单例模型（懒加载， 与embedding 模型同款模式）
_reranker_model = None

def get_reranker_model():
    """获取BGE Reranker单例（CPU推理）"""
    global _reranker_model
    if _reranker_model is None:
        #use_fp16=False:cpu 不支持半精度加速，用FP32
        #模型从HF缓存加载（容器已挂载 ./models/hf-cache）
        _reranker_model = FlagReranker('BAAI/bge-reranker-base', use_fp16=False, device='cpu')
    return _reranker_model

def rerank_chunks(query: str,chunks: List[Dict[str, Any]], top_k: int = 5) -> List[Dict[str, Any]]:
    """
    对召回候选块做重排，返回分数最高的前top_k个
    :param query: 原始搜索问题
    :param chunks: search_similar 召回且通过阈值过滤的候选块
    :param top_k: 精排后保留的块数
    """
    if not chunks:
        return []
    model = get_reranker_model()

    #1.构造pair:[[query, 候选块1]，[query, 候选块2]，...]
    pairs = [[query, c["content"]] for c in chunks]

    #2.批量打分，normalize=True 把分数归一化到0-1（便于解释和对比）
    scores = model.compute_score(pairs, normalize=True)
    if isinstance(scores, float): #单条输入时返回float,统一转成列表
        scores = [scores]

    #3.把分数挂到每个块上，按分数降序排序，取前top_k
    for chunk, score in zip(chunks, scores):
        chunk["rerank_score"] = round(float(score), 4)
    ranked = sorted(chunks, key=lambda c: c["rerank_score"], reverse=True)
    return ranked[:top_k]