import { createReadStream } from 'node:fs';
import { open, rename, rm } from 'node:fs/promises';
import { createInterface } from 'node:readline';
import { randomUUID } from 'node:crypto';
import { providerId } from '../card_normalization/provider_id.ts';

async function* records(path: string) {
    const lines = createInterface({ input: createReadStream(path, 'utf8'), crlfDelay: Infinity });
    for await (const line of lines) if (line.trim()) yield JSON.parse(line);
}

async function convert(cardsPath: string, observations: string, output: string) {
    const cards = new Map<string, { platform: string; id: string | null }>();
    for await (const card of records(cardsPath)) {
        if (!card.row_id || cards.has(card.row_id)) throw Error('Неоднозначный row_id: ' + card.row_id);
        cards.set(card.row_id, { platform: card.platform, id: providerId(card.platform, card) });
    }
    const temp = output + '.' + randomUUID() + '.tmp';
    const file = await open(temp, 'wx');
    try {
        for await (const row of records(observations)) {
            const fail = (why: string) => { throw Error(row.collection_id + ': ' + why); };
            const date = row.collected_at?.match(/^(\d{4}-\d{2}-\d{2})(?:T| |$)/)?.[1];
            if (!date || !row.scenario_id || !row.platform) fail('нужны дата, сценарий и площадка');
            if (!['ok', 'empty', 'load_error', 'parse_error'].includes(row.status)) fail('неизвестный статус');
            const performers: string[] = [];
            if (!Array.isArray(row.organic_top5) || row.organic_top5.length !== 5) fail('нужны пять позиций');
            for (const slot of row.organic_top5) {
                if (row.status === 'empty' && slot.state !== 'empty') fail('противоречивая пустая выдача');
                if (row.status !== 'ok' || slot.state === 'empty') continue;
                if (slot.state !== 'filled') fail('неизвестная органическая позиция');
                const card = cards.get(slot.row_id);
                if (!card?.id || card.platform !== row.platform) fail('нет ID исполнителя для ' + slot.row_id);
                performers.push(card!.id!);
            }
            await file.writeFile(JSON.stringify({ date, scenario_id: row.scenario_id,
                platform: row.platform, status: row.status, performers }) + '\n');
        }
        await file.close();
        await rename(temp, output);
    } finally {
        await file.close();
        await rm(temp, { force: true });
    }
}

const [cards, observations, output] = process.argv.slice(2);
if (!cards || !observations || !output) throw Error('Нужны cards.jsonl search_results.jsonl round.jsonl');
await convert(cards, observations, output);
