import { Canvas } from '@react-three/fiber';
import * as THREE from 'three';
import GuardianModel from './GuardianModel';
import GuardianSpeech from './GuardianSpeech';
import DashboardPanel from '../dashboard/DashboardPanel';
import CompanionIdentityPanel from '../../features/identity/CompanionIdentityPanel';
import CompanionMannequin from '../effects/CompanionMannequin';
import { useIdentity } from '../../api/IdentityContext';
import { getColorScheme, type ColorScheme } from '../../features/identity/appearancePresets';
import { IdentityClient } from '../../api/identityClient';
import type { ColorVector } from '../../core/use-visual-intent';

export interface GuardianProps {
  identityClient?: IdentityClient;
}

function hexToColorVector(hex: string): ColorVector {
  const c = new THREE.Color(hex);
  return { r: c.r, g: c.g, b: c.b, blinkHz: 0 };
}

export default function Guardian({ identityClient }: GuardianProps) {
  const { identity } = useIdentity();
  const colorScheme: ColorScheme | null = identity
    ? getColorScheme(identity.appearance_preset_id)
    : null;

  return (
    <div className="flex-1 flex flex-col gap-3 min-h-0">
      {identityClient && (
        <CompanionIdentityPanel client={identityClient} />
      )}

      <div className="relative flex-1 min-h-0 rounded-2xl overflow-hidden glass">
        <Canvas
          camera={{ position: [0, 0.3, 2.8], fov: 40 }}
          dpr={[1, 2]}
          gl={{ antialias: true, alpha: true }}
          style={{ background: 'transparent' }}
        >
          <ambientLight intensity={0.3} />
          <pointLight position={[0, 2, 2]} intensity={0.8} color="#00d4ff" />
          <pointLight position={[-1, -1, 2]} intensity={0.4} color="#7c3aed" />

          {identity && colorScheme ? (
            <CompanionMannequin
              animationIntent={[]}
              color={hexToColorVector(colorScheme.accentColor)}
              energy={0.5}
              bodyColor={colorScheme.bodyColor}
              accentColor={colorScheme.accentColor}
            />
          ) : (
            <GuardianModel />
          )}
        </Canvas>
      </div>

      <GuardianSpeech />

      <DashboardPanel />
    </div>
  );
}
