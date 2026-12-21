export function httpUrl(value?: string | null) {
    if (!value) return null;
    try {
        const url = new URL(value);
        return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url : null;
    } catch {
        return null;
    }
}

export function providerId(platform: string, card?: {url?: string; profile_id?: string | null; seller_id?: string | null}, row?: {url?: string | null}) {
    const url = httpUrl(card?.url ?? row?.url);
    if (platform === 'Профи.ру') {
        return card?.profile_id || (url && /(^|\.)profi\.ru$/u.test(url.hostname)
            ? url.searchParams.get('profileId') : null);
    }
    if (platform === 'Авито Услуги') return card?.seller_id || null;
    if (platform === 'Яндекс Исполнители' && url && /(^|\.)yandex\.ru$/u.test(url.hostname)) {
        return url.pathname.match(/^\/profile\/[^/]+-(\d+)\/?$/u)?.[1] ?? null;
    }
    return null;
}
