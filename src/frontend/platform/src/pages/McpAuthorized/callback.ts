/**
 * 授权成功页收到的 callback 参数：千问客户端在本机起的回调地址，授权码就是通过它交给千问的。
 *
 * 安全要求：只接受本机回环地址上的普通 http 地址。否则这个页面会变成「带任意地址的开放跳转」，
 * 攻击者可以构造链接，让员工的授权码被发到外部服务器。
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
