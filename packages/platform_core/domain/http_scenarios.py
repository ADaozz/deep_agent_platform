"""Authoritative HTTP/HTTPS workflow scenario presets and domain metadata.

Pure domain module: ZERO imports from adapters, FastAPI, or external HTTP libraries.
Used by both backend preflight/validation and frontend workflow node pickers.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

HttpEntryGroup = Literal["web_collect", "api_request"]
HttpRecommendedAuth = Literal["browser_session", "http_api", "none"]
HttpParseMode = Literal["auto", "json", "html_text", "raw"]


@dataclass(frozen=True)
class HttpScenarioPreset:
    scenario_id: str
    entry_group: HttpEntryGroup
    category: str
    category_label: str
    display_name: str
    short_label: str
    description: str
    brand_key: str
    recommended_auth_mode: HttpRecommendedAuth
    supported_auth_modes: tuple[str, ...]
    default_domains: tuple[str, ...]
    login_url: str | None
    default_probe_url: str | None
    default_method: str
    default_url_template: str
    default_parse_mode: HttpParseMode
    spa_warning_hint: str | None = None
    default_api_key_header: str = "X-API-Key"
    supports_shared_scope: bool = True

    def to_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        raw["supported_auth_modes"] = list(self.supported_auth_modes)
        raw["default_domains"] = list(self.default_domains)
        return raw


HTTP_SCENARIO_PRESETS: tuple[HttpScenarioPreset, ...] = (
    HttpScenarioPreset(
        scenario_id="xiaohongshu",
        entry_group="web_collect",
        category="social",
        category_label="社媒与内容",
        display_name="小红书",
        short_label="社媒",
        description="复用个人 Chrome 登录态读取小红书笔记页、搜索结果或接口数据",
        brand_key="xiaohongshu",
        recommended_auth_mode="browser_session",
        supported_auth_modes=("browser_session",),
        default_domains=("www.xiaohongshu.com", "edith.xiaohongshu.com"),
        login_url="https://www.xiaohongshu.com",
        default_probe_url="https://www.xiaohongshu.com/explore",
        default_method="GET",
        default_url_template="https://www.xiaohongshu.com/explore",
        default_parse_mode="auto",
        spa_warning_hint="若网页正文为空壳，建议在 Chrome DevTools Network 面板复制实际数据接口的 Copy as cURL 同步登录态。",
        supports_shared_scope=False,
    ),
    HttpScenarioPreset(
        scenario_id="x_twitter",
        entry_group="web_collect",
        category="social",
        category_label="社媒与内容",
        display_name="X (Twitter)",
        short_label="社媒",
        description="通过个人 Chrome 登录态或 X API Bearer Token 获取动态、主页与话题数据",
        brand_key="x_twitter",
        recommended_auth_mode="browser_session",
        supported_auth_modes=("browser_session", "bearer"),
        default_domains=("x.com", "api.x.com", "twitter.com"),
        login_url="https://x.com/i/flow/login",
        default_probe_url="https://x.com/home",
        default_method="GET",
        default_url_template="https://api.x.com/2/users/by/username/{{inputs.username}}",
        default_parse_mode="auto",
        spa_warning_hint="X 网页端为重度 SPA，推荐绑定 X API Bearer Token 访问 api.x.com，或在 Chrome DevTools 复制 GraphQL 接口的 cURL。",
        supports_shared_scope=True,
    ),
    HttpScenarioPreset(
        scenario_id="douyin",
        entry_group="web_collect",
        category="social",
        category_label="社媒与内容",
        display_name="抖音",
        short_label="短视频",
        description="复用个人 Chrome 登录态访问抖音热点、创作者主页或网页接口",
        brand_key="douyin",
        recommended_auth_mode="browser_session",
        supported_auth_modes=("browser_session",),
        default_domains=("www.douyin.com", "www.iesdouyin.com"),
        login_url="https://www.douyin.com",
        default_probe_url="https://www.douyin.com",
        default_method="GET",
        default_url_template="https://www.douyin.com",
        default_parse_mode="auto",
        spa_warning_hint="抖音部分页面依赖前端动态签名，若返回空壳或风控页，请刷新 Chrome 登录态或切换至具体数据接口。",
        supports_shared_scope=False,
    ),
    HttpScenarioPreset(
        scenario_id="web_traffic",
        entry_group="web_collect",
        category="traffic",
        category_label="网站流量",
        display_name="网站流量与监测",
        short_label="流量",
        description="采集站点公开页面、SEO 元数据，或通过登录态 / API Key 拉取流量分析平台数据",
        brand_key="web_traffic",
        recommended_auth_mode="browser_session",
        supported_auth_modes=("browser_session", "api_key", "bearer", "none"),
        default_domains=(),
        login_url=None,
        default_probe_url=None,
        default_method="GET",
        default_url_template="https://{{inputs.domain}}",
        default_parse_mode="html_text",
        spa_warning_hint="支持免认证抓取公开网页，也可绑定 Chrome 登录态或分析平台 API Key。",
        supports_shared_scope=True,
    ),
    HttpScenarioPreset(
        scenario_id="ecommerce",
        entry_group="web_collect",
        category="ecommerce",
        category_label="电商行情",
        display_name="电商商品与行情",
        short_label="电商",
        description="获取商品详情、活动价格或店铺接口数据（支持 Chrome 登录态或开放平台 API）",
        brand_key="ecommerce",
        recommended_auth_mode="browser_session",
        supported_auth_modes=("browser_session", "api_key", "bearer", "none"),
        default_domains=("item.jd.com", "www.taobao.com", "detail.tmall.com"),
        login_url="https://www.taobao.com",
        default_probe_url=None,
        default_method="GET",
        default_url_template="https://item.jd.com/{{inputs.sku_id}}.html",
        default_parse_mode="html_text",
        spa_warning_hint="电商站点常有登录校验或风控，建议同步目标站点的 Chrome 登录态并配置精确商品接口地址。",
        supports_shared_scope=True,
    ),
    HttpScenarioPreset(
        scenario_id="maps_reviews",
        entry_group="web_collect",
        category="maps",
        category_label="地图点评",
        display_name="地图与店铺点评",
        short_label="点评",
        description="读取地图 POI / 商户点评信息（支持大众点评 Chrome 登录态或高德/地图开放 API Key）",
        brand_key="maps_reviews",
        recommended_auth_mode="browser_session",
        supported_auth_modes=("browser_session", "api_key", "none"),
        default_domains=("www.dianping.com", "restapi.amap.com"),
        login_url="https://www.dianping.com",
        default_probe_url=None,
        default_method="GET",
        default_url_template="https://restapi.amap.com/v3/place/text?keywords={{inputs.keyword}}",
        default_parse_mode="auto",
        spa_warning_hint="使用大众点评等站点请选择 Chrome 登录态；使用高德等地图接口请添加 API Key 连接器。",
        supports_shared_scope=True,
    ),
    HttpScenarioPreset(
        scenario_id="custom_web",
        entry_group="web_collect",
        category="general",
        category_label="通用网页",
        display_name="自定义网页抓取",
        short_label="网页",
        description="抓取任意公开网页或需要个人 Chrome 登录态的业务网页，自动提取标题与正文",
        brand_key="browser",
        recommended_auth_mode="none",
        supported_auth_modes=("none", "browser_session", "bearer", "api_key"),
        default_domains=(),
        login_url=None,
        default_probe_url=None,
        default_method="GET",
        default_url_template="https://example.com",
        default_parse_mode="html_text",
        supports_shared_scope=True,
    ),
    HttpScenarioPreset(
        scenario_id="github_public",
        entry_group="api_request",
        category="developer",
        category_label="代码与开源",
        display_name="GitHub 公开数据",
        short_label="GitHub",
        description="直接拉取 GitHub 仓库、Release、Issues 与统计数据（免凭证即用，绑定 Token 可提额并访问私有库）",
        brand_key="github",
        recommended_auth_mode="none",
        supported_auth_modes=("none", "bearer"),
        default_domains=("api.github.com", "github.com"),
        login_url="https://github.com/settings/tokens",
        default_probe_url="https://api.github.com/rate_limit",
        default_method="GET",
        default_url_template="https://api.github.com/repos/{{inputs.repo}}",
        default_parse_mode="json",
        supports_shared_scope=True,
    ),
    HttpScenarioPreset(
        scenario_id="custom_api",
        entry_group="api_request",
        category="general",
        category_label="开放与业务接口",
        display_name="自定义 HTTP / HTTPS 接口",
        short_label="API",
        description="调用任意 REST / JSON 接口，支持 API Key（可自定义请求头如 PRIVATE-TOKEN）、Bearer、Basic 与 OAuth 凭证",
        brand_key="http_api",
        recommended_auth_mode="http_api",
        supported_auth_modes=("bearer", "api_key", "basic", "oauth", "none", "browser_session"),
        default_domains=(),
        login_url=None,
        default_probe_url=None,
        default_method="GET",
        default_url_template="https://api.example.com/v1/items",
        default_parse_mode="json",
        default_api_key_header="X-API-Key",
        supports_shared_scope=True,
    ),
)

_PRESETS_BY_ID: dict[str, HttpScenarioPreset] = {p.scenario_id: p for p in HTTP_SCENARIO_PRESETS}


def get_http_scenario(scenario_id: str | None) -> HttpScenarioPreset | None:
    if not scenario_id:
        return None
    return _PRESETS_BY_ID.get(scenario_id.strip().lower())


def list_http_scenarios(*, entry_group: HttpEntryGroup | None = None) -> list[dict[str, Any]]:
    items = HTTP_SCENARIO_PRESETS
    if entry_group is not None:
        items = tuple(p for p in items if p.entry_group == entry_group)
    return [p.to_dict() for p in items]
