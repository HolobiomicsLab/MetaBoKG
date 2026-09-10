from utils.config import panredu_map

for key, map in panredu_map.items():
    if key in ['ENVOEnvironmentBiome','ENVOEnvironmentMaterial','BiologicalSex','LifeStage','HealthStatus','AgeInYears']:
        l = [value for value in map.keys()]
        print(f'{key}: {l}')