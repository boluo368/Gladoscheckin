import json
import os
import logging
import datetime
import time
import random
from typing import Dict, List, Optional, Tuple
from pypushdeer import PushDeer
from playwright.sync_api import sync_playwright, BrowserContext, Page
from playwright_stealth import stealth_sync


def beijing_time_converter(timestamp):
    utc_dt = datetime.datetime.fromtimestamp(timestamp, tz=datetime.timezone.utc)
    beijing_tz = datetime.timezone(datetime.timedelta(hours=8))
    beijing_dt = utc_dt.astimezone(beijing_tz)
    return beijing_dt.timetuple()


BEIJING_TZ = datetime.timezone(datetime.timedelta(hours=8))

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
root_logger = logging.getLogger()
for handler in root_logger.handlers:
    if hasattr(handler, 'formatter') and handler.formatter is not None:
        handler.formatter.converter = beijing_time_converter
logger = logging.getLogger(__name__)

ENV_PUSH_KEY = "PUSHDEER_SENDKEY"
ENV_COOKIES = "GLADOS_COOKIES"
ENV_EXCHANGE_PLAN = "GLADOS_EXCHANGE_PLAN"

CHECKIN_URL = "https://glados.cloud/api/user/checkin"
STATUS_URL = "https://glados.cloud/api/user/status"
POINTS_URL = "https://glados.cloud/api/user/points"
EXCHANGE_URL = "https://glados.cloud/api/user/exchange"
CHECKIN_PAGE_URL = "https://glados.cloud/console/checkin"

EXCHANGE_POINTS = {"plan100": 100, "plan200": 200, "plan500": 500}
EXCHANGE_GRADES = [(100, 10), (200, 30), (500, 100)]


def parse_cookie_to_playwright(cookie_str: str) -> List[Dict]:
    """把 cookie 字符串转为 Playwright 要求的格式"""
    cookies = []
    for item in cookie_str.split(";"):
        item = item.strip()
        if "=" in item:
            name, value = item.split("=", 1)
            cookies.append({
                "name": name,
                "value": value,
                "domain": ".glados.cloud",
                "path": "/",
                "httpOnly": False,
                "secure": True
            })
    return cookies


def human_like_mouse_move(page: Page, selector: str):
    """模拟真人鼠标曲线移动到目标元素"""
    element = page.locator(selector)
    box = element.bounding_box()
    if not box:
        return
    # 目标点加随机偏移，不精准点在中心
    target_x = box["x"] + random.randint(5, int(box["width"] - 5))
    target_y = box["y"] + random.randint(5, int(box["height"] - 5))
    # 分多段移动，模拟人手曲线
    steps = random.randint(15, 30)
    start_x = random.randint(100, 800)
    start_y = random.randint(100, 500)
    for i in range(steps):
        progress = i / steps
        # 加正弦偏移，模拟手抖动
        x = start_x + (target_x - start_x) * progress + random.randint(-3, 3)
        y = start_y + (target_y - start_y) * progress + random.randint(-2, 2)
        page.mouse.move(x, y)
        time.sleep(random.uniform(0.01, 0.03))


def human_like_scroll(page: Page):
    """模拟真人随机滚动页面"""
    scroll_height = random.randint(100, 400)
    for _ in range(random.randint(2, 4)):
        page.mouse.wheel(0, random.randint(50, 150))
        time.sleep(random.uniform(0.2, 0.5))
    time.sleep(random.uniform(0.5, 1.2))


def load_config() -> Tuple[str, List[str], str]:
    push_key_env = os.environ.get(ENV_PUSH_KEY)
    raw_cookies_env = os.environ.get(ENV_COOKIES)
    exchange_plan_env = os.environ.get(ENV_EXCHANGE_PLAN)

    if not push_key_env:
        logger.warning(f"环境变量 '{ENV_PUSH_KEY}' 未设置，将跳过推送。")
        push_key = ''
    else:
        push_key = push_key_env

    if not raw_cookies_env:
        logger.warning(f"环境变量 '{ENV_COOKIES}' 未设置，无账号可签到。")
        cookies_list = []
    else:
        cookies_list = [cookie.strip() for cookie in raw_cookies_env.split('&') if cookie.strip()]
        if not cookies_list:
            raise ValueError(f"环境变量 '{ENV_COOKIES}' 已设置，但无有效Cookie（请检查格式，多账号用&分隔）。")

    if not exchange_plan_env:
        logger.warning(f"环境变量 '{ENV_EXCHANGE_PLAN}' 未设置，使用默认计划 'plan500'。")
        exchange_plan = "plan500"
    else:
        if exchange_plan_env in EXCHANGE_POINTS:
            exchange_plan = exchange_plan_env
            logger.info(f"使用指定兑换计划: {exchange_plan}")
        else:
            logger.warning(f"兑换计划 '{exchange_plan_env}' 无效，使用默认 'plan500'。")
            exchange_plan = "plan500"

    logger.info(f"共加载 {len(cookies_list)} 个账号Cookie。")
    logger.info(f"推送密钥状态: {'已设置' if push_key_env else '未设置'}。")
    logger.info(f"当前兑换计划: {exchange_plan}。")
    return push_key, cookies_list, exchange_plan


def api_request(context: BrowserContext, url: str, method: str, data: Optional[Dict] = None) -> Optional[Dict]:
    """在浏览器上下文内调用 API，共享 Cookie 和验证状态"""
    time.sleep(random.uniform(0.8, 2.0))
    try:
        if method.upper() == 'POST':
            response = context.request.post(url, data=data)
        elif method.upper() == 'GET':
            response = context.request.get(url)
        else:
            logger.error(f"不支持的HTTP方法: {method}")
            return None

        logger.info(f"接口 {url} 响应前300字符: {response.text()[:300]}")
        if not response.ok:
            logger.warning(f"请求 {url} 失败，状态码: {response.status}，响应内容: {response.text()}")
            return None
        return response.json()
    except Exception as e:
        logger.error(f"请求 {url} 出错: {e}")
        return None


def checkin_and_process(context: BrowserContext, exchange_plan: str) -> Tuple[str, str, str, str, str, str]:
    status_msg = "签到请求失败"
    points_gained = "0"
    remaining_days = "获取剩余天数失败"
    remaining_points = "获取剩余积分失败"
    exchange_msg = "兑换跳过或失败"
    user_email = "获取邮箱失败"

    page = context.new_page()
    # 注入反检测隐身脚本
    stealth_sync(page)
    
    checkin_response_data = None

    # 监听签到接口响应，捕获返回结果
    def handle_response(response):
        nonlocal checkin_response_data
        if CHECKIN_URL in response.url:
            try:
                checkin_response_data = response.json()
            except:
                pass

    page.on("response", handle_response)

    try:
        # 访问签到页面
        page.goto(CHECKIN_PAGE_URL, wait_until="domcontentloaded", timeout=60000)
        time.sleep(random.uniform(2, 4))
        
        # 真人模拟：随机滚动 + 随机停留
        human_like_scroll(page)
        time.sleep(random.uniform(1, 2))

        # 真人模拟：鼠标曲线移动到签到按钮，悬停再点击
        human_like_mouse_move(page, 'button:has-text("签到")')
        time.sleep(random.uniform(0.5, 1.2))
        
        # 点击签到
        page.locator('button:has-text("签到")').click()
        page.wait_for_load_state("networkidle", timeout=15000)
        time.sleep(random.uniform(1.5, 3))

    except Exception as e:
        logger.error(f"页面签到操作失败: {e}")
        page.close()
        return status_msg, points_gained, remaining_days, remaining_points, exchange_msg, user_email

    page.close()

    # 解析签到结果
    if checkin_response_data:
        try:
            response_message = checkin_response_data.get('message', '无消息字段')
            points_gained = str(checkin_response_data.get('points', 0))
            response_code = checkin_response_data.get('code', -1)
            response_lower = response_message.lower()

            is_repeat = (
                "today's observation logged" in response_lower
                or "return tomorrow" in response_lower
                or "repeat" in response_lower
                or "already" in response_lower
                or "已签到" in response_message
                or "明天再来" in response_message
            )

            if is_repeat:
                status_msg = "重复签到，明天再来"
                points_gained = "0"
            elif response_code == 0:
                got_points = checkin_response_data.get('points', 0)
                if got_points > 0:
                    status_msg = f"签到成功，获得 {points_gained} 积分"
                else:
                    status_msg = "重复签到，明天再来"
                    points_gained = "0"
            else:
                status_msg = f"签到失败：{response_message}"
                points_gained = "0"
        except Exception as e:
            logger.error(f"解析签到响应失败: {e}")
    else:
        status_msg = "未捕获到签到响应"

    # 查询账号状态
    status_data = api_request(context, STATUS_URL, 'GET')
    if status_data:
        try:
            user_email = status_data.get('data', {}).get('email', '获取邮箱失败')
            left_days_float = status_data.get('data', {}).get('leftDays', None)
            if left_days_float is not None:
                remaining_days = f"{int(float(left_days_float))} 天"
            else:
                remaining_days = "获取剩余天数失败 (响应结构异常)"
        except Exception as e:
            logger.error(f"解析状态响应失败: {e}")
            remaining_days = "获取剩余天数失败 (解析错误)"

    # 查询账号积分
    points_data = api_request(context, POINTS_URL, 'GET')
    if points_data:
        try:
            points_float = points_data.get('points', None)
            if points_float is not None:
                remaining_points = f"{int(float(points_float))} 积分"
            else:
                remaining_points = "获取剩余积分失败 (响应结构异常)"
        except Exception as e:
            logger.error(f"解析积分响应失败: {e}")
            remaining_points = "获取剩余积分失败 (解析错误)"

    # 积分兑换逻辑
    current_points_numeric = 0
    try:
        if points_data:
            current_points_numeric = int(float(points_data.get('points', 0)))
    except (ValueError, TypeError):
        logger.warning(f"无法解析积分数值，跳过兑换判断: {remaining_points}")

    required_points = EXCHANGE_POINTS.get(exchange_plan, 500)
    if current_points_numeric >= required_points:
        logger.info(f"积分充足，执行兑换: {exchange_plan} (需{required_points}分，当前{current_points_numeric}分)")
        exchange_data = api_request(context, EXCHANGE_URL, 'POST', {"planType": exchange_plan})
        if exchange_data:
            try:
                code = exchange_data.get('code', -1)
                if code == 0:
                    exchange_msg = f"兑换成功：{exchange_plan}"
                else:
                    detailed_msg = exchange_data.get('message', "未知错误")
                    exchange_msg = f"兑换失败: {exchange_plan}, 错误码: {code}, 详情: {detailed_msg}"
            except Exception as e:
                logger.error(f"解析兑换响应失败: {e}")
                exchange_msg = f"兑换响应解析失败: {exchange_plan}"
        else:
            exchange_msg = f"兑换请求失败：{exchange_plan}"
    else:
        logger.info(f"积分不足，跳过兑换: 需{required_points}分，当前{current_points_numeric}分")
        exchange_msg = f"积分不足，未兑换: {exchange_plan}"

    return status_msg, points_gained, remaining_days, remaining_points, exchange_msg, user_email


def format_push_content(results: List[Dict[str, str]]) -> Tuple[str, str]:
    success_count = sum(1 for r in results if "签到成功" in r['status'])
    repeat_count = sum(1 for r in results if "重复签到" in r['status'])
    fail_count = sum(1 for r in results if "失败" in r['status'])
    title = f'GLaDOS签到结果: 成功{success_count} | 重复{repeat_count} | 失败{fail_count}'

    content_lines = []
    for i, res in enumerate(results, 1):
        content_lines.append(f"【账号 {i}】")
        content_lines.append(f"  邮箱：{res['email']}")
        try:
            current_points = int(res['points_total'].split(' ')[0]) if res['points_total'] != "获取剩余积分失败" else 0
        except (IndexError, ValueError):
            current_points = 0
            res['points_total'] = "0 积分"
        try:
            points_gained = f"+{int(res['points'])}" if res['points'] != "0" else "+0"
        except ValueError:
            points_gained = "+0"
        content_lines.append(f"  当前积分：{current_points} ({points_gained})")
        content_lines.append(f"  剩余天数：{res['days']}")
        content_lines.append(f"  签到结果：{res['status']}")
        content_lines.append(f"  兑换选项：")
        for need_p, get_d in EXCHANGE_GRADES:
            if current_points >= need_p:
                content_lines.append(f"    ✅ {need_p}分 → {get_d}天 (可兑换)")
            else:
                lack_p = need_p - current_points
                content_lines.append(f"    ❌ {need_p}分 → {get_d}天 (差{lack_p}分)")
        if i < len(results):
            content_lines.append("")

    push_time = datetime.datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")
    content_lines.append("")
    content_lines.append(f"📅 推送时间（北京时间）：{push_time}")
    content = "\n".join(content_lines)
    return title, content


def main():
    push_key, cookies_list, exchange_plan = load_config()

    if not cookies_list:
        logger.error("未找到有效Cookie，程序退出。")
        title, content = "GLaDOS签到结果", "# 未找到有效的Cookie，请检查环境变量配置！"
    else:
        results = []
        with sync_playwright() as p:
            # 启动浏览器：无头模式 + 反检测参数 + 适配Linux环境
            browser = p.chromium.launch(
                headless=True,
                args=[
                    '--disable-blink-features=AutomationControlled',
                    '--no-sandbox',
                    '--disable-dev-shm-usage',
                    '--start-maximized'
                ]
            )

            for idx, cookie_str in enumerate(cookies_list, 1):
                logger.info(f"开始处理第 {idx} 个账号...")
                time.sleep(random.uniform(3, 6))

                # 创建独立上下文，加载对应 Cookie
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                    viewport={"width": 1280, "height": 720},
                    locale="zh-CN"
                )
                context.add_cookies(parse_cookie_to_playwright(cookie_str))

                try:
                    status, points, days, points_total, exchange, email = checkin_and_process(context, exchange_plan)
                    results.append({
                        'status': status,
                        'points': points,
                        'days': days,
                        'points_total': points_total,
                        'exchange': exchange,
                        'email': email
                    })
                except Exception as e:
                    logger.error(f"第 {idx} 个账号处理出错: {e}", exc_info=True)
                    results.append({
                        'status': f"处理异常：{str(e)}",
                        'points': "0",
                        'days': "获取失败",
                        'points_total': "获取失败",
                        'exchange': "跳过",
                        'email': "获取失败"
                    })
                finally:
                    context.close()

            browser.close()

        title, content = format_push_content(results)
        logger.info(f"推送标题: {title}")
        logger.info(f"推送内容:\n{content}")

    # 发送推送
    if not push_key:
        logger.info("未配置推送密钥，跳过推送。")
    else:
        try:
            pushdeer = PushDeer(pushkey=push_key)
            pushdeer.send_text(title, desp=content)
            logger.info("推送通知发送成功。")
        except Exception as e:
            logger.error(f"推送发送失败: {e}")


if __name__ == '__main__':
    main()
