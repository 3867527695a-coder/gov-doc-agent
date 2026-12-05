from src.graph import graph

cfg = {"configurable": {"thread_id": "t1"}}
inputs = {"user_request": "写一份关于开展2026年度安全生产检查的通知",
          "writer_strategy": "strict"}
for step in graph.stream(inputs, config=cfg):
    for node, out in step.items():
        print(f"\n== {node} 节点==")
        for k, v in out.items():
            print(f"  {k}（node节点属性）: {str(v)[:80]}（属性值）",end="",flush=True)
