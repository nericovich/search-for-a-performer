import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const first = 'Первый';
const second = 'Повторный';
const statuses = new Set(['ok', 'empty', 'load_error', 'parse_error', 'unknown']);
const serviceValues = ['0', '1', '2', 'unknown'];
const conditionValues = ['да', 'нет', 'unknown'];

type Scenario = { id: string; type: string; query: string; condition: string | null };
type Markup = {
    id: string; scenario: string; platform: string; slice: string;
    url: string | null; date: string | null; service: string | number | null;
    condition: string | null; evidence: string | null;
};
type ArchiveInventory = {
    archives: number; cardIds: string[]; snapshotKeys: [string, string, string][];
    dates: string[]; repeated: number; outsidePlan: number;
    dailyCards: [string, string, string, string, string][];
    dailySnapshots: [string, string, string, string][];
};
type Book = { scenarios: Scenario[]; markup: Markup[]; evidence?: ArchiveInventory | null };
type Key = Pick<Markup, 'scenario' | 'slice' | 'platform'>;
type Slot = { state: 'filled' | 'empty' | 'unknown'; row_id?: string | null };
type Observation = {
    scenario_id: string; slice: string; platform: string; collection_id: string;
    collected_at?: string | null; status: string; organic_top5: Slot[]; ads?: unknown[];
    entered_query?: string | null; city?: string | null; filters?: Record<string, unknown> | null;
};
type Card = {
    row_id: string; platform?: string; url?: string; profile_id?: string | null;
    seller_id?: string | null;
};
type Metrics = Key & {
    status: string; date: string | null; ads: number;
    query_mismatch: number; city: string | null; search_filters: string | null;
    filled: number; unknown_slots: number; unlabelled: number; unknown_labels: number;
    exact: number; upper: number; identified: number; unique_providers: number;
    available: number; confirmed: number; scored: number;
};
type Overlap = { scenario: string; platform: string; first: string; second: string;
    union_size: number; intersection_size: number };
type Benchmark = { scope: string; seconds: number; peak_mib: number; source: string };
type PilotSlot = Pick<Markup, 'id' | 'service' | 'condition' | 'evidence'>;
type PilotReview = Key & { date: string; source: string; slots: PilotSlot[] };

const key = (row: Key) => JSON.stringify([row.scenario, row.slice, row.platform]);
const normalize = (value: unknown) => String(value ?? '').trim().toLowerCase().replaceAll('ё', 'е').replace(/\s+/gu, ' ');
const average = (values: number[]) => values.length ? values.reduce((sum, v) => sum + v, 0) / values.length : null;
const dateOf = (value?: string | null) => value?.match(/^\d{4}-\d{2}-\d{2}(?=$|T| )/)?.[0] ?? null;

function filterSignature(filters?: Record<string, unknown> | null) {
    if (!filters) return null;
    return JSON.stringify(filters, (_key, value) => {
        if (!value || typeof value !== 'object' || Array.isArray(value)) return value;
        return Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]]));
    });
}

function comparable(left: Metrics, right: Metrics) {
    return !left.query_mismatch && !right.query_mismatch
        && (!left.city || !right.city || left.city === right.city)
        && (left.platform !== right.platform || left.search_filters === null || right.search_filters === null
            || left.search_filters === right.search_filters);
}

function repeatInWindow(firstDate: string | null, repeatDate: string | null) {
    if (!firstDate || !repeatDate) return false;
    const days = (Date.parse(repeatDate) - Date.parse(firstDate)) / 86_400_000;
    return days >= 7 && days <= 10;
}

function requireValue(condition: unknown, message: string): asserts condition {
    if (!condition) throw new Error(message);
}

function index<T>(items: T[], identify: (item: T) => string, name: string) {
    const result = new Map<string, T>();
    for (const item of items) {
        const id = identify(item);
        requireValue(id && !result.has(id), `${name}: пустой или повторный ключ ${id}`);
        result.set(id, item);
    }
    return result;
}

function readJsonl<T>(file?: string): T[] {
    if (!file) return [];
    return readFileSync(file, 'utf8').replace(/^\uFEFF/, '').split(/\r?\n/u).flatMap((line, i) => {
        if (!line.trim()) return [];
        try {
            const row = JSON.parse(line);
            requireValue(row && typeof row === 'object' && !Array.isArray(row), 'ожидается объект');
            return [row];
        } catch (error) {
            throw new Error(`${file}:${i + 1}: ${error}`);
        }
    });
}

function httpUrl(value?: string | null) {
    if (!value) return null;
    try {
        const url = new URL(value);
        return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url : null;
    } catch {
        return null;
    }
}

function providerId(platform: string, card?: Card, row?: Markup) {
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

function classify(row: PilotSlot | undefined, scenario: Scenario) {
    const service = normalize(row?.service);
    const needsCondition = Boolean(normalize(scenario.condition) && normalize(scenario.condition) !== 'без условия');
    const condition = needsCondition ? normalize(row?.condition) : 'да';
    requireValue(!service || serviceValues.includes(service), `${row?.id}: неверная итоговая оценка услуги`);
    requireValue(!condition || conditionValues.includes(condition), `${row?.id}: неверная итоговая оценка условия`);
    const unknown = Number(service === 'unknown' || condition === 'unknown');
    if (!service || !condition) return { verdict: null, unknown };
    if (service === '2' && condition === 'да') return { verdict: 'exact', unknown };
    if (['2', 'unknown'].includes(service) && condition !== 'нет') return { verdict: 'possible', unknown };
    return { verdict: 'other', unknown };
}

function quality(rows: Pick<Metrics, 'scored' | 'exact' | 'upper'>[]) {
    const scored = rows.filter(row => row.scored);
    return {
        n: scored.length,
        precision: [average(scored.map(row => row.exact / 5)), average(scored.map(row => row.upper / 5))],
        success: [average(scored.map(row => Number(row.exact > 0))), average(scored.map(row => Number(row.upper > 0)))],
    };
}

function summarize(rows: Metrics[]) {
    const confirmed = rows.filter(row => row.confirmed);
    const withProviders = confirmed.filter(row => row.filled > 0 && row.identified === row.filled);
    return {
        ...quality(rows),
        total: rows.length, observed: rows.filter(row => row.status !== 'missing').length,
        available: rows.filter(row => row.available).length, confirmed: confirmed.length,
        short: confirmed.filter(row => row.filled > 0 && row.filled < 5).length,
        empty: confirmed.filter(row => row.filled === 0).length,
        loadErrors: rows.filter(row => row.status === 'load_error').length,
        parseErrors: rows.filter(row => row.status === 'parse_error').length,
        unknownStatus: rows.filter(row => row.status === 'unknown').length,
        unknownLabels: rows.reduce((sum, row) => sum + row.unknown_labels, 0),
        unknownSlots: rows.filter(row => row.status === 'ok').reduce((sum, row) => sum + row.unknown_slots, 0),
        pendingLabels: confirmed.reduce((sum, row) => sum + row.unlabelled, 0),
        ads: rows.reduce((sum, row) => sum + row.ads, 0),
        queryMismatches: rows.filter(row => row.query_mismatch).length,
        meanLength: average(confirmed.map(row => row.filled)),
        repeatRate: average(withProviders.map(row => (row.filled - row.unique_providers) / row.filled)),
        repeatN: withProviders.length,
    };
}

function overlapSummary(rows: Overlap[]) {
    const comparable = rows.filter(row => row.union_size > 0);
    return { value: average(comparable.map(row => row.intersection_size / row.union_size)), n: comparable.length };
}

function analyze(book: Book, observations: Observation[], cards: Card[], archive: Observation[]) {
    const scenarios = index(book.scenarios, row => row.id, 'Сценарии');
    const markup = index(book.markup, row => row.id, 'Разметка');
    const cardById = index(cards, row => row.row_id, 'Карточки');
    const plan = new Map(book.markup.map(row => [key(row), row]));
    const sourceRows = book.markup.filter(row => httpUrl(row.url));
    const linksByObservation = new Map<string, number>();
    for (const row of sourceRows) {
        const id = key(row);
        linksByObservation.set(id, (linksByObservation.get(id) ?? 0) + 1);
    }
    const archivedByObservation = new Map<string, number>();
    for (const id of book.evidence?.cardIds ?? []) {
        const observation = key(markup.get(id)!);
        archivedByObservation.set(observation, (archivedByObservation.get(observation) ?? 0) + 1);
    }
    const archivedSnapshots = new Set((book.evidence?.snapshotKeys ?? []).map(row => JSON.stringify(row)));
    const platforms = [...new Set(book.markup.map(row => row.platform))];
    const types = [...new Set(book.markup.map(row => scenarios.get(row.scenario)?.type))];
    requireValue(plan.size && !types.includes(undefined), 'План разметки пуст или содержит неизвестные сценарии');

    const db = new DatabaseSync(':memory:');
    try {
        db.exec(readFileSync(new URL('./metrics.sql', import.meta.url), 'utf8'));
        const addObservation = db.prepare('INSERT INTO observation VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)');
        const addSlot = db.prepare('INSERT INTO slot VALUES (?, ?, ?, ?, ?, ?, ?, ?)');
        const errors: { scenario: string; slice: string; platform: string; rank: number;
            verdict: string; url: string | null; evidence: string | null }[] = [];
        const useObservation = (planned: Key, observation?: Observation, score = true) => {
            const { scenario, slice, platform } = planned;
            const source = observation?.organic_top5;
            if (observation) {
                requireValue(statuses.has(observation.status) && Array.isArray(source) && source.length === 5 &&
                    source.every(slot => ['filled', 'empty', 'unknown'].includes(slot?.state)),
                    `${observation.collection_id}: нужен статус и пять нормализованных позиций`);
                requireValue(observation.status !== 'empty' || source.every(slot => slot.state === 'empty'),
                    `${observation.collection_id}: пустая выдача должна содержать пять пустых позиций`);
                requireValue(observation.status !== 'load_error' || source.every(slot => slot.state === 'unknown'),
                    `${observation.collection_id}: позиции при ошибке загрузки должны быть неизвестны`);
            }
            const entered = normalize(observation?.entered_query);
            const queryMismatch = entered !== '' && entered !== normalize(scenarios.get(scenario)!.query);
            addObservation.run(scenario, slice, platform, observation?.status ?? 'missing',
                dateOf(observation?.collected_at), observation?.ads?.length ?? 0,
                Number(queryMismatch), normalize(observation?.city) || null, filterSignature(observation?.filters));
            for (let i = 0; i < 5; i++) {
                const slot = source?.[i];
                const id = slot?.state === 'filled' ? slot.row_id : null;
                const mark = id ? markup.get(id) : undefined;
                const card = id ? cardById.get(id) : undefined;
                requireValue(!card?.platform || card.platform === platform, `Площадка карточки ${id} не совпадает с выдачей`);
                requireValue(!score || !mark || key(mark) === key(planned), `Строка ${id} не совпадает с планом выдачи`);
                const { verdict, unknown } = score && slot?.state === 'filled'
                    ? classify(mark, scenarios.get(scenario)!) : { verdict: null, unknown: 0 };
                addSlot.run(scenario, slice, platform, i + 1, slot?.state ?? 'unknown', verdict,
                    unknown, providerId(platform, card, score ? mark : undefined));
                if (!queryMismatch && verdict && verdict !== 'exact' && mark && observation?.status === 'ok') {
                    errors.push({ scenario, slice, platform, rank: i + 1, verdict,
                        url: httpUrl(mark.url ?? card?.url)?.href ?? null, evidence: mark.evidence });
                }
            }
        };
        const queryMetrics = () => db.prepare('SELECT * FROM observation_metrics ORDER BY platform, slice, scenario').all() as Metrics[];
        const queryOverlap = (rows: Metrics[], eligible = comparable) => {
            const byKey = new Map(rows.map(row => [key(row), row]));
            const pairs = db.prepare('SELECT * FROM provider_overlap').all() as Overlap[];
            return pairs.filter(row => eligible(
                byKey.get(key({ ...row, slice: row.first }))!,
                byKey.get(key({ ...row, slice: row.second }))!,
            ));
        };
        index(observations, row => row.collection_id, 'Журнал');
        const supplied = index(observations, row => key({ ...row, scenario: row.scenario_id }), 'Срез');
        for (const id of supplied.keys()) requireValue(plan.has(id), `Наблюдение вне плана: ${id}`);
        for (const [id, row] of plan) useObservation(row, supplied.get(id));
        const rows = queryMetrics();
        const hasSearchContext = (row: Metrics) => row.city !== null && row.search_filters !== null
            && normalize(supplied.get(key(row))?.entered_query) !== '';
        const compareSlices = (left: Metrics, right: Metrics) =>
            hasSearchContext(left) && hasSearchContext(right) && comparable(left, right)
            && repeatInWindow(left.date, right.date);
        const overlap = queryOverlap(rows, compareSlices);
        const slices = [first, second];
        const makePair = (left: Metrics[], right: Metrics[], compare = comparable) => {
            const byScenario = new Map(right.map(row => [row.scenario, row]));
            const shared = left.flatMap(row => {
                const pair = byScenario.get(row.scenario);
                return row.available && pair?.available ? [{ left: row, right: pair }] : [];
            });
            const eligible = shared.filter(pair => compare(pair.left, pair.right));
            const scored = eligible.filter(pair => pair.left.scored && pair.right.scored);
            return {
                available: eligible.length, excluded: shared.length - eligible.length,
                left: quality(scored.map(pair => pair.left)),
                right: quality(scored.map(pair => pair.right)),
            };
        };

        const platformsCompared = slices.flatMap(slice => platforms.flatMap((left, i) =>
            platforms.slice(i + 1).map(right => ({
                slice, names: [left, right],
                ...makePair(rows.filter(row => row.slice === slice && row.platform === left),
                    rows.filter(row => row.slice === slice && row.platform === right)),
            }))));
        const slicesCompared = platforms.map(platform => ({
            platform,
            ...makePair(rows.filter(row => row.platform === platform && row.slice === first),
                rows.filter(row => row.platform === platform && row.slice === second), compareSlices),
            overlap: overlapSummary(overlap.filter(row => row.platform === platform && row.first === first && row.second === second)),
        }));
        const byType = slices.flatMap(slice => platforms.flatMap(platform => [null, ...types].flatMap(type => {
            const group = rows.filter(row => row.slice === slice && row.platform === platform &&
                (!type || scenarios.get(row.scenario)?.type === type));
            const links = group.reduce((count, row) => count + (linksByObservation.get(key(row)) ?? 0), 0);
            const archiveCards = group.reduce((count, row) => count + (archivedByObservation.get(key(row)) ?? 0), 0);
            const archiveSnapshots = group.filter(row => archivedSnapshots.has(key(row))).length;
            return group.length ? [{ slice, platform, type, links, archiveCards, archiveSnapshots, ...summarize(group) }] : [];
        })));
        const mismatches = new Map<string, { scenario: string; planned: string; observed: string; count: number; url: string }>();
        for (const row of sourceRows.filter(row => row.platform === 'Профи.ру')) {
            const url = httpUrl(row.url)!;
            const observed = url.searchParams.get('searchTerm');
            const scenario = scenarios.get(row.scenario)!;
            if (!observed || normalize(observed) === normalize(scenario.query)) continue;
            const id = JSON.stringify([row.scenario, observed]);
            const previous = mismatches.get(id);
            url.searchParams.delete('wizardSession');
            if (previous) previous.count++;
            else mismatches.set(id, { scenario: row.scenario, planned: scenario.query, observed, count: 1, url: url.href });
        }

        db.exec('DELETE FROM slot; DELETE FROM observation');
        index(archive, row => row.collection_id, 'Архив');
        for (const entry of archive) {
            const date = dateOf(entry.collected_at);
            requireValue(date && entry.platform && scenarios.has(entry.scenario_id),
                `${entry.collection_id}: нужны дата, площадка и сценарий из справочника`);
            requireValue(!db.prepare('SELECT 1 FROM observation WHERE scenario = ? AND slice = ? AND platform = ?')
                .get(entry.scenario_id, date, entry.platform),
                `В архиве несколько наблюдений для ${entry.scenario_id} / ${entry.platform} / ${date}`);
            useObservation({ scenario: entry.scenario_id, platform: entry.platform, slice: date }, entry, false);
        }
        const massRows = queryMetrics();
        const massOverlap = queryOverlap(massRows);
        const mass = [...new Set(massRows.map(row => row.platform))].flatMap(platform => {
            const rows = massRows.filter(row => row.platform === platform);
            const dates = [...new Set(rows.map(row => row.slice))].sort();
            return dates.map((date, i) => {
                const daily = rows.filter(row => row.slice === date);
                return {
                    platform, date, previous: dates[i - 1] ?? null, ...summarize(daily),
                    overlap: overlapSummary(massOverlap.filter(row => row.platform === platform &&
                        row.first === dates[i - 1] && row.second === date)),
                };
            });
        });

        return {
            byType, platformsCompared, slicesCompared, mass,
            errors: errors.filter(error => rows.some(row => key(row) === key(error) && row.confirmed)),
            evidence: book.evidence ? {
                archives: book.evidence.archives, cards: book.evidence.cardIds.length,
                snapshots: archivedSnapshots.size, dates: book.evidence.dates,
                repeated: book.evidence.repeated, outsidePlan: book.evidence.outsidePlan,
                daily: [...new Set([...book.evidence.dailySnapshots, ...book.evidence.dailyCards].map(row => JSON.stringify([row[0], row[3]])))].map(value => {
                    const [date, platform] = JSON.parse(value) as [string, string];
                    const snapshots = book.evidence!.dailySnapshots.filter(row => row[0] === date && row[3] === platform);
                    const cards = book.evidence!.dailyCards.filter(row => row[0] === date && row[3] === platform);
                    return { date, platform, snapshots: snapshots.length, cards: cards.length,
                        scenarios: new Set(snapshots.map(row => row[1])).size };
                }).sort((a, b) => a.date.localeCompare(b.date) || a.platform.localeCompare(b.platform)),
            } : null,
            mismatches: [...mismatches.values()],
            totals: {
                ...summarize(rows), scenarios: scenarios.size, sourceRows: sourceRows.length,
                finalized: sourceRows.filter(row => {
                    const { verdict } = classify(row, scenarios.get(row.scenario)!);
                    return verdict !== null;
                }).length,
                dates: [...new Set(sourceRows.flatMap(row => dateOf(row.date) ?? []))].sort(),
            },
        };
    } finally {
        db.close();
    }
}

function pilotReviews(book: Book, file?: string) {
    if (!file) return [];
    const items: PilotReview[] = JSON.parse(readFileSync(file, 'utf8'));
    requireValue(Array.isArray(items), 'Пилотная разметка должна быть массивом выдач');
    const scenarios = new Map(book.scenarios.map(row => [row.id, row]));
    const markup = new Map(book.markup.map(row => [row.id, row]));
    index(items, key, 'Пилотная разметка');
    return items.map(review => {
        const scenario = scenarios.get(review.scenario);
        requireValue(scenario && dateOf(review.date) && review.source && Array.isArray(review.slots)
            && review.slots.length === 5, `${review.scenario}: для пилота нужны пять карточек, дата и источник`);
        index(review.slots, row => row.id, 'Карточки пилота');
        const slots = review.slots.map(slot => {
            const row = markup.get(slot.id);
            requireValue(row && key(row) === key(review) && slot.evidence,
                `${slot.id}: карточка пилота должна соответствовать плану и иметь основание оценки`);
            const { verdict } = classify(slot, scenario);
            requireValue(verdict, `${slot.id}: итог пилотной оценки отсутствует`);
            return { ...slot, verdict };
        });
        const exact = slots.filter(row => row.verdict === 'exact').length;
        const upper = slots.filter(row => row.verdict !== 'other').length;
        return { ...review, slots, query: scenario.query, type: scenario.type, conditionLabel: scenario.condition,
            ...quality([{ scored: 1, exact, upper }]) };
    });
}

function benchmarks(file?: string): Benchmark[] {
    if (!file) return [];
    const items = JSON.parse(readFileSync(file, 'utf8'));
    requireValue(Array.isArray(items) && items.every(row => row && typeof row.scope === 'string' && row.scope.trim() &&
        Number.isFinite(row.seconds) && row.seconds >= 0 && Number.isFinite(row.peak_mib) && row.peak_mib >= 0 &&
        typeof row.source === 'string' && row.source.trim()), 'Ожидается массив замеров: scope, seconds, peak_mib, source');
    return items;
}

function main() {
    const { values } = parseArgs({ options: {
        format: { type: 'string', default: 'html' }, workbook: { type: 'string' }, observations: { type: 'string' }, cards: { type: 'string' },
        'handler-dir': { type: 'string' }, 'handler-benchmark': { type: 'string' }, 'handler-source': { type: 'string' },
        archive: { type: 'string' }, benchmarks: { type: 'string' },
        'evidence-zip': { type: 'string', multiple: true }, pilot: { type: 'string' },
        output: { type: 'string', default: 'dashboard-output/index.html' },
        python: { type: 'string', default: 'python3' },
    } });
    requireValue(['html', 'json'].includes(values.format), '--format должен быть html или json');
    requireValue(values.workbook, 'Укажите --workbook с командной таблицей XLSX');
    const exported = execFileSync(values.python, [
        fileURLToPath(new URL('./export_workbook.py', import.meta.url)),
        resolve(values.workbook), ...(values['evidence-zip'] ?? []).map(path => resolve(path)),
    ], { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 });
    const book: Book = JSON.parse(exported);
    const data = analyze(book, readJsonl(values.observations), readJsonl(values.cards), readJsonl(values.archive));
    const handler = values['handler-dir'] || values['handler-benchmark'] ? (() => {
        requireValue(values['handler-source']?.trim(), 'Укажите происхождение CSV в --handler-source');
        return JSON.parse(execFileSync(values.python, [
            fileURLToPath(new URL('./read_handler.py', import.meta.url)), values['handler-dir'] ?? '',
            values['handler-benchmark'] ?? '', values['handler-source']!,
        ], { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 }));
    })() : null;
    const safeJson = JSON.stringify({ ...data, handler, pilot: pilotReviews(book, values.pilot), benchmarks: [...benchmarks(values.benchmarks), ...(handler?.timings ?? [])] }).replaceAll('<', '\\u003c');
    const html = values.format === 'json' ? safeJson + '\n'
        : readFileSync(new URL('./index.html', import.meta.url), 'utf8').replace('const data = null;', () => `const data = ${safeJson};`);
    const target = resolve(values.output);
    mkdirSync(dirname(target), { recursive: true });
    const temporary = `${target}.${process.pid}.tmp`;
    writeFileSync(temporary, html);
    renameSync(temporary, target);
    console.log(target);
}

try {
    main();
} catch (error) {
    console.error(error instanceof Error ? error.message : error);
    process.exitCode = 1;
}
