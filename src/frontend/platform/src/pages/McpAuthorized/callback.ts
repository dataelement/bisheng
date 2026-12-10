/**
 * 授权成功页收到的 callback 参数：千问客户端在本机起的回调地址，授权码就是通过它交给千问的。
 *
 * 安全要求：只接受两类地址，否则这个页面会变成「带任意地址的开放跳转」，攻击者可以构造链接，
 * 让员工的授权码被发到外部服务器：
 * 1. 本机回环地址上的普通 http 地址（千问办公 2.4 及以前，客户端在本机起回调端口）；
 * 2. 千问办公 2.5 桌面端的深链 qwenwork-cn://mcp-oauth（只认这一个主机，不带路径、用户信息和锚点）。
 */
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]']);

export function parseLoopbackCallback(raw: string | null | undefined): string | null {
    if (!raw) return null;
    let url: URL;
    try {
        url = new URL(raw);
    } catch {
        return null;
    }
    if (url.protocol !== 'http:') return null;
    if (url.username || url.password) return null;
    if (!LOOPBACK_HOSTS.has(url.hostname)) return null;
    return raw;
}

const APP_SCHEME = 'qwenwork-cn:';
const APP_HOST = 'mcp-oauth';

export type ParsedCallback = { url: string; kind: 'loopback' | 'app' };

export function parseCallback(raw: string | null | undefined): ParsedCallback | null {
    if (!raw) return null;
    if (parseLoopbackCallback(raw)) return { url: raw, kind: 'loopback' };
    let url: URL;
    try {
        url = new URL(raw);
    } catch {
        return null;
    }
    if (url.protocol !== APP_SCHEME) return null;
    if (url.hostname !== APP_HOST) return null;
    if (url.username || url.password || url.port || url.hash) return null;
    if (url.pathname && url.pathname !== '/') return null;
    return { url: raw, kind: 'app' };
}
