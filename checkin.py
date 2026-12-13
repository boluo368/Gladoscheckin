import cloudscraper
import requests
import json
import os
import logging
import datetime
import time
import random
from typing import Dict, List, Optional, Tuple
from pypushdeer import PushDeer


def parse_cookie_str(cookie_str: str) -> Dict[str, str]:
    """把 cookie 字符串转为字典"""
    cookie_dict = {}
    for item in cookie_str.split(";"):
        item = item.strip()
        if "=" in item:
            k, v = item.split("=", 1)
            cookie_dict[k] = v
    return cookie_dict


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

CHECKIN_DATA = {"token": "glados.cloud"}

HEADERS_TEMPLATE = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://glados.cloud/console/checkin",
    "Origin": "https://glados.cloud",
    "Content-Type": "application/json;charset=UTF-8",
    "Sec-Ch-Ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "Connection": "keep-alive"
}

EXCHANGE_POINTS = {"plan100": 100, "plan200": 200, "plan500": 500}
EXCHANGE_GRADES = [(100, 10), (200, 30), (500, 100)]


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


def make_request(url: str, method: str, headers: Dict[str, str], data: Optional[Dict] = None, cookie_str: str = "") -> Optional[requests.Response]:
    # 每个请求前随机停顿
    time.sleep(random.uniform(0.8, 2.2))
    scraper = cloudscraper.create_scraper()
    session_headers = headers.copy()
    # 不再手动加 cookie 头，交给 scraper 会话
    session_headers.pop("cookie", None)
    scraper.cookies.update(parse_cookie_str(cookie_str))

    try:
        if method.upper() == 'POST':
            response = scraper.post(url, headers=session_headers, json=data)
        elif method.upper() == 'GET':
            response = scraper.get(url, headers=session_headers)
        else:
            logger.error(f"不支持的HTTP方法: {method}")
            return None

        logger.info(f"接口 {url} 响应前300字符: {response.text[:300]}")
        if not response.ok:
            logger.warning(f"请求 {url} 失败，状态码: {response.status_code}，响应内容: {response.text}")
            return None
        return response
    except cloudscraper.exceptions.CloudflareException as e:
        logger.error(f"请求 {url} 被Cloudflare拦截，无法通过人机验证: {e}")
        return None
    except requests.exceptions.RequestException as e:
        logger.error(f"请求 {url} 发生网络错误: {e}")
        return None


def checkin_and_process(cookie: str, exchange_plan: str) -> Tuple[str, str, str, str, str, str]:
    # 账号之间也随机停顿
    time.sleep(random.uniform(2, 4))
    status_msg = "签到请求失败"
    points_gained = "0"
    remaining_days = "获取剩余天数失败"
    remaining_points = "获取剩余积分失败"
    exchange_msg = "兑换跳过或失败"
    user_email = "获取邮箱失败"

    checkin_response = make_request(CHECKIN_URL, 'POST', HEADERS_TEMPLATE, CHECKIN_DATA, cookie_str=cookie)
    if not checkin_response:
        return status_msg, points_gained, remaining_days, remaining_points, exchange_msg, user_email

    try:
        checkin_data = checkin_response.json()
        response_message = checkin_data.get('message', '无消息字段')
        points_gained = str(checkin_data.get('points', 0))
        response_code = checkin_data.get('code', -1)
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
            got_points = checkin_data.get('points', 0)
            if got_points > 0:
                status_msg = f"签到成功，获得 {points_gained} 积分"
            else:
                status_msg = "重复签到，明天再来"
                points_gained = "0"
        else:
            status_msg = f"签到失败：{response_message}"
            points_gained = "0"
    except json.JSONDecodeError:
        logger.error(f"解析签到响应失败: {checkin_response.text}")
        return status_msg, points_gained, remaining_days, remaining_points, exchange_msg, user_email

    status_response = make_request(STATUS_URL, 'GET', HEADERS_TEMPLATE, cookie_str=cookie)
    if status_response:
        try:
            status_data = status_response.json()
            user_email = status_data.get('data', {}).get('email', '获取邮箱失败')
            left_days_float = status_data.get('data', {}).get('leftDays', None)
            if left_days_float is not None:
                remaining_days = f"{int(float(left_days_float))} 天"
            else:
                remaining_days = "获取剩余天数失败 (响应结构异常)"
        except json.JSONDecodeError:
            logger.error(f"解析状态响应失败: {status_response.text}")
            remaining_days = "获取剩余天数失败 (JSON解析错误)"
        except (ValueError, TypeError):
            logger.error(f"解析剩余天数出错: {status_data.get('data', {}).get('leftDays', 'unknown')}")
            remaining_days = "获取剩余天数失败 (数值转换错误)"
    else:
        remaining_days = "获取剩余天数失败 (HTTP请求失败)"

    points_response = make_request(POINTS_URL, 'GET', HEADERS_TEMPLATE, cookie_str=cookie)
    points_data = {}
    if points_response:
        try:
            points_data = points_response.json()
            points_float = points_data.get('points', None)
            if points_float is not None:
                remaining_points = f"{int(float(points_float))} 积分"
            else:
                remaining_points = "获取剩余积分失败 (响应结构异常)"
        except json.JSONDecodeError:
            logger.error(f"解析积分响应失败: {points_response.text}")
            remaining_points = "获取剩余积分失败 (JSON解析错误)"
        except (ValueError, TypeError):
            logger.error(f"解析剩余积分出错: {points_data.get('points', 'unknown')}")
            remaining_points = "获取剩余积分失败 (数值转换错误)"
    else:
        remaining_points = "获取剩余积分失败 (HTTP请求失败)"

    current_points_numeric = 0
    try:
        current_points_numeric = int(float(points_data.get('points', 0)))
    except (ValueError, TypeError):
        logger.warning(f"无法解析积分数值，跳过兑换判断: {remaining_points}")

    required_points = EXCHANGE_POINTS.get(exchange_plan, 500)
    if current_points_numeric >= required_points:
        logger.info(f"积分充足，执行兑换: {exchange_plan} (需{required_points}分，当前{current_points_numeric}分)")
        exchange_response = make_request(EXCHANGE_URL, 'POST', HEADERS_TEMPLATE, {"planType": exchange_plan}, cookie_str=cookie)
        if exchange_response:
            try:
                exchange_data = exchange_response.json()
                code = exchange_data.get('code', -1)
                if code == 0:
                    exchange_msg = f"兑换成功：{exchange_plan}"
                else:
                    detailed_msg = exchange_data.get('message', "未知错误")
                    exchange_msg = f"兑换失败: {exchange_plan}, 错误码: {code}, 详情: {detailed_msg}"
            except json.JSONDecodeError:
                logger.error(f"解析兑换响应失败: {exchange_response.text}")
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
    try:
        push_key, cookies_list, exchange_plan = load_config()
        if not cookies_list:
            logger.error("未找到有效Cookie，程序退出。")
            title, content = "GLaDOS签到结果", "# 未找到有效的Cookie，请检查环境变量配置！"
        else:
            results = []
            for idx, cookie in enumerate(cookies_list, 1):
                logger.info(f"开始处理第 {idx} 个账号...")
                status, points, days, points_total, exchange, email = checkin_and_process(cookie, exchange_plan)
                results.append({
                    'status': status,
                    'points': points,
                    'days': days,
                    'points_total': points_total,
                    'exchange': exchange,
                    'email': email
                })
            title, content = format_push_content(results)
            logger.info(f"推送标题: {title}")
            logger.info(f"推送内容:\n{content}")
    except Exception as e:
        logger.error(f"程序执行出错: {e}", exc_info=True)
        push_time = datetime.datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")
        title = "GLaDOS签到结果"
        content = f"❌ 脚本执行出错：{str(e)}\n\n📅 推送时间（北京时间）：{push_time}"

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
