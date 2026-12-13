"""Domain: the seed has one domain, "improve SIA itself".

The domain and the Workflow keep only this thin boundary: the Workflow learns "what this kind of work must deliver"
only through brief(). No plugin framework. When a second domain joins, this boundary is expected to change.
"""

NAME = "改进 SIA 自身"


def brief(request: str) -> str:
    return (f"这是一项「{NAME}」的工作。改进需求：{request}\n"
            "要做到：在实现区里对 SIA 自己的代码做出改动，并附上能证明改动有效的测试。")
