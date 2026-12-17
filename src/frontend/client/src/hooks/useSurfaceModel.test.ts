import { renderHook } from '@testing-library/react';
import { readAdminDefaultModelId } from './useChatModelResolution';
import { useSurfaceModel } from './useSurfaceModel';

const models = [{ id: '1', displayName: 'A' }, { id: '2', displayName: 'B' }, { id: '3', displayName: 'C' }];

it('uses the first visible workbench model for a new panel even if the model list is stale', () => {
    localStorage.clear();
    const config = { chat_default_model_id: null, models: [models[1]] };
    const open = (workbench: unknown) => renderHook(() => useSurfaceModel({
        userId: 'u1', surfaceKey: 'fileAi', models, adminDefaultId: readAdminDefaultModelId(workbench, 'daily'),
    })).result.current.model.id;
    expect(open(config)).toBe(2);
    expect(open(undefined)).toBe(3);
    localStorage.setItem('bs:u1:surfaceModel:fileAi', '3');
    expect(open({ ...config, models: models.slice(1) })).toBe(3);
});
