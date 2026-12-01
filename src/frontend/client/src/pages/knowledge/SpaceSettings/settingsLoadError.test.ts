import {
    PERMISSION_DENIED,
    PROVIDER_UNAVAILABLE,
    settingsLoadErrorMessageKey,
} from './settingsLoadError';

/**
 * A provider outage must not be reported as a permission problem.
 *
 * Reading a WeKnora space's settings calls the provider; the gate in front of it
 * is `visible`, which a space administrator has already passed. So 18089 has to
 * reach the user as "the external service is unavailable", and only an actual
 * refusal may blame access.
 */
describe('settings load failure message', () => {
    test('an unavailable provider is not a permission problem', () => {
        expect(settingsLoadErrorMessageKey(PROVIDER_UNAVAILABLE)).toBe('com_knowledge.provider_unavailable');
    });

    test('a real refusal says so', () => {
        expect(settingsLoadErrorMessageKey(PERMISSION_DENIED)).toBe('com_knowledge.provider_load_denied');
    });

    test.each([500, 503, 99999, null, undefined])(
        'an unknown failure (%s) does not mention access',
        (status) => {
            const key = settingsLoadErrorMessageKey(status);
            expect(key).toBe('com_knowledge.provider_load_failed');
            expect(key).not.toContain('denied');
        },
    );
});
