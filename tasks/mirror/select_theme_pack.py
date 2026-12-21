from time import monotonic, sleep

from module.automation import TextMatchResult, auto
from module.config import cfg, theme_list
from module.decorator.decorator import begin_and_finish_time_log
from module.logger import log
from tasks.base.back_init_menu import back_init_menu
from utils.path_manager import path_manager


def _drag_select_pack(pack, *, timeout: float = 10.0, interval: float = 0.25) -> bool:
    # 模板 theme_pack_features.png 匹配的是卡包右上角的放大镜按钮，
    # 直接从放大镜中心按下容易误触打开卡包详情弹窗，改为从卡包正中偏下位置拖入卡槽。
    scale = cfg.set_win_size / 1080
    drag_x = max(0, int(pack[0] - 80 * scale))
    drag_y = max(0, int(pack[1] + 140 * scale))
    # 拖拽一次，连续两次截图均未识别到卡包及选包页标志且识别到后续页面，才提前返回 True；
    # 若 1.25s 后卡包页与 >=3 个卡包仍完整停留在原地，则提前结束等待并触发重试；
    # 若选包页已连续退场 >=4 帧但因进层加载动画超长导致后续界面尚未淡入，超时后仍确认选包已生效。
    auto.mouse_drag_down(drag_x, drag_y)
    started = monotonic()
    deadline = started + timeout
    confirmed_frames = 0
    off_pack_frames = 0
    while monotonic() < deadline:
        screenshot = auto.take_screenshot(interval=interval)
        now = monotonic()
        if now >= deadline:
            break
        if screenshot is None:
            confirmed_frames = 0
        else:
            packs = auto.find_element(
                "mirror/theme_pack/theme_pack_features.png", find_type="image_with_multiple_targets"
            )
            in_pack_page = bool(auto.find_element("mirror/theme_pack/feature_theme_pack_assets.png"))
            if packs and len(packs) >= 3 and in_pack_page and (now - started) >= 1.25:
                log.info("拖拽选包后卡包页仍停留在原地，提前重试")
                return False
            off_pack_frames = off_pack_frames + 1 if (not packs and not in_pack_page) else 0
            selected = (
                not packs
                and not in_pack_page
                and (
                    auto.find_element("mirror/road_in_mir/legend_assets.png")
                    or auto.find_element("mirror/road_in_mir/event_effect_button.png", threshold=0.75)
                    or auto.find_element("mirror/road_in_mir/select_encounter_reward_card_assets.png")
                )
            )
            confirmed_frames = confirmed_frames + 1 if selected else 0
            if confirmed_frames >= 2:
                return True
        sleep(min(interval, max(0, deadline - monotonic())))
    if off_pack_frames >= 4:
        log.info("卡包页已连续退场（进层动画加载中），确认选包成功")
        return True
    log.info("未能确认卡包选择成功，重试")
    return False


def _theme_packs_banner_cleared() -> bool:
    """进层横幅彻底退场时，顶部难度切换按钮也会一并恢复可见。"""
    return bool(
        auto.find_element("mirror/theme_pack/normal_assets.png")
        or auto.find_element("mirror/theme_pack/hard_assets.png")
    )


def _find_ready_theme_packs(banner_deadline: float):
    """获取当前可见主题包；若进层横幅仍遮挡中间区域且未超时，返回 None 等待下一帧。"""
    packs = auto.find_element(
        "mirror/theme_pack/theme_pack_features.png",
        find_type="image_with_multiple_targets",
        take_screenshot=True,
    )
    if not packs:
        return None
    if monotonic() < banner_deadline and (len(packs) < 3 or not _theme_packs_banner_cleared()):
        log.debug(f"仅识别到 {len(packs)} 个主题包或进层横幅未退场，继续等待...")
        sleep(0.35)
        return None
    return packs


def get_theme_pack_difficulty():
    if auto.find_element("mirror/theme_pack/normal_assets.png", take_screenshot=True):
        return "normal"
    if auto.find_element("mirror/theme_pack/hard_assets.png"):
        return "hard"


def switch_theme_pack_difficulty(hard_mode=False):
    target = "hard" if hard_mode else "normal"
    current = get_theme_pack_difficulty()
    if current is None:
        log.info("无法确认当前镜牢主题包难度，继续选择主题包")
        return
    if current == target:
        return
    if not auto.click_element(f"mirror/theme_pack/{current}_assets.png"):
        log.info("无法确认当前镜牢主题包难度，继续选择主题包")
        return
    sleep(0.5)  # 短等后轮询难度切换完成
    switched = None
    deadline = monotonic() + 1.8
    while monotonic() < deadline:
        switched = get_theme_pack_difficulty()
        if switched == target:
            break
        sleep(0.25)
    log.info(f"镜牢主题包难度切换{'成功' if switched == target else '失败'}: {current} -> {switched}")


@begin_and_finish_time_log(task_name="选择镜牢主题包")
# 选择镜牢主题包
def select_theme_pack(hard_mode=False, floor=None, team_num=None, use_custom_theme_pack_weight=False):
    loop_count = 30
    auto.model = "clam"
    scale = cfg.set_win_size / 1080
    if path_manager.current_language == "zh_cn":
        theme_pack_list_zh = theme_list.get_effective_theme_pack_list(
            hard_mode, "zh_cn", team_num, use_custom_theme_pack_weight
        )
        theme_pack_list_en = {}
    elif path_manager.current_language == "en":
        theme_pack_list_zh = {}
        theme_pack_list_en = theme_list.get_effective_theme_pack_list(
            hard_mode, "en", team_num, use_custom_theme_pack_weight
        )
    else:
        theme_pack_list_zh = theme_list.get_effective_theme_pack_list(
            hard_mode, "zh_cn", team_num, use_custom_theme_pack_weight
        )
        theme_pack_list_en = theme_list.get_effective_theme_pack_list(
            hard_mode, "en", team_num, use_custom_theme_pack_weight
        )
    # 游戏更新后新增的主题包尚未收录时的兜底权重，取自「未知 / unknown」配置项
    unknown_weight = int(theme_pack_list_zh.get("未知", theme_pack_list_en.get("unknown", -5)))
    refresh_times = 3
    drag_failures = 0
    banner_wait_deadline = monotonic() + 9.0
    if auto.find_element("mirror/road_in_mir/legend_assets.png", take_screenshot=True):
        return
    while True:
        # 自动截图
        if auto.take_screenshot() is None:
            continue
        if auto.find_element("mirror/road_in_mir/legend_assets.png"):
            return

        try:
            all_theme_pack = _find_ready_theme_packs(banner_wait_deadline)
            if floor == 5 and cfg.select_event_pack:
                if all_theme_pack:
                    all_theme_pack.sort(key=lambda pos: (pos[0], pos[1]))
                    log.debug(f"选择卡包: {all_theme_pack[0]}")
                    if not _drag_select_pack(all_theme_pack[0]):
                        drag_failures += 1
                        if drag_failures >= 3:
                            break
                        continue
                    msg = "此次主题包选择了最左边的（活动）卡包"
                    log.info(msg)
                    return
            weight_list = []
            pack_name = []
            if all_theme_pack:
                if floor == 5 and cfg.skip_event_pack:
                    all_theme_pack.sort(key=lambda pos: (pos[0], pos[1]))
                    all_theme_pack.pop(0)  # 删除最左边的卡包
                for pack in all_theme_pack:
                    top_left = (
                        max(pack[0] - 210 * scale, 0),
                        max(pack[1] - 60 * scale, 0),
                    )
                    bottom_right = (
                        min(pack[0] + 60 * scale, cfg.set_win_size * 16 / 9),
                        min(pack[1] + 390 * scale, cfg.set_win_size),
                    )
                    crop = (top_left[0], top_left[1], bottom_right[0], bottom_right[1])
                    result = auto.find_language_text(theme_pack_list_zh, theme_pack_list_en, crop)
                    if isinstance(result, TextMatchResult):
                        theme_pack_weight = result.value
                        theme_pack_name = result.text
                    else:
                        theme_pack_weight = unknown_weight
                        theme_pack_name = "unknown"

                    weight_list.append(theme_pack_weight)  # 采用最大值的形式，权重越大，优先级越高
                    pack_name.append(theme_pack_name)

                # 选择权重最大的主题包
                max_weight = max(weight_list)
                log.debug(f"当前主题包权重列表：{list(zip(pack_name, weight_list))}")
                # 如果存在权重最大值大于等于优选阈值的主题包，则选择该主题包
                if max_weight >= int(theme_list.preferred_thresholds):
                    max_index = weight_list.index(max_weight)
                    pack = all_theme_pack[max_index]
                    log.debug(f"选择卡包: {pack}")
                    if not _drag_select_pack(pack):
                        drag_failures += 1
                        if drag_failures >= 3:
                            break
                        continue
                    msg = f"此次选择卡包关键词：{pack_name[max_index]}"
                    log.info(msg)
                    return

        except Exception as e:
            log.error(f"识别主题包出错:{e}")
            continue

        if refresh_times >= 0 and auto.click_element("mirror/theme_pack/refresh_assets.png"):
            refresh_times -= 1
            auto.mouse_to_blank()
            sleep(0.45)
            continue
        if refresh_times >= 0 and loop_count < 15:
            auto.mouse_to_blank(move_back=False)

        # 如果多次刷新仍无达到优选阈值的主题包，则选择权重最大的主题包
        if refresh_times <= 0:
            try:
                max_weight = max(weight_list)
                max_index = weight_list.index(max_weight)
                pack = all_theme_pack[max_index]
                log.debug(f"选择卡包: {pack}")
                if not _drag_select_pack(pack):
                    drag_failures += 1
                    if drag_failures >= 3:
                        break
                    continue
                log.debug("无匹配最低阈值的主题包，选择最高权重主题包")
                msg = f"无匹配最低阈值的主题包，选择最高权重主题包\n此次选择卡包关键词：{pack_name[max_index]}"
                log.info(msg)
                return
            except Exception as e:
                log.error(f"选择主题包出错:{e},尝试回到初始界面")
                back_init_menu()
                break

        loop_count -= 1
        if loop_count < 20:
            auto.model = "normal"
        if loop_count < 10:
            auto.model = "aggressive"
        if loop_count < 0:
            log.error("无法选取主题包,尝试回到初始界面")
            back_init_menu()
            break
    log.error("无法选取主题包,尝试回到初始界面")
    back_init_menu()
