"""Central string protocol for hotel labels that authorize pause-menu keys.

Keeping these labels in one dependency-free module avoids action/worker code
importing hotel vision modules just to recognize a menu request.
"""

PREFIX = '希尔伯特旅馆 · '

# The ordinary door-navigation timeout. The route may override the reason
# with an earlier visual stall, but the displayed Seen label is this one.
PAUSE_LABEL = PREFIX + '找门或过门超时 · 打开暂停菜单'
# A battle-hourglass room whose target search is exhausted. The same native
# position reset used for lost door crests restarts recognition from the
# room entrance instead of waiting for a manual approach.
GLASS_RESET_LABEL = PREFIX + '未能识别到战斗沙漏 · 打开暂停菜单重置位置'
PAUSE_CLOSE_LABEL = PREFIX + '关闭暂停页继续'
CHECKOUT_RESET_LABEL = PREFIX + '未找到退房门，打开暂停菜单重置位置'
PAUSE_SPRINT = PREFIX + '速刷 · 核对提前结算，打开暂停菜单'

# Labels from all full-run modes that may be sent to the pause-menu action.
BASE_PAUSE_LABELS = (PAUSE_LABEL, GLASS_RESET_LABEL, PAUSE_CLOSE_LABEL,
                     CHECKOUT_RESET_LABEL)


def is_pause_label(label):
    """True for full-run pause requests; sprint additionally checks config."""
    return label in BASE_PAUSE_LABELS
