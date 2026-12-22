export default {
  "version": 1,
  "framingTabs": [
    {
      "id": "shot-size",
      "label": "Shot Size"
    },
    {
      "id": "angle-roll",
      "label": "Angle & Roll"
    },
    {
      "id": "lens-perspective",
      "label": "Lens / Perspective"
    },
    {
      "id": "camera-height",
      "label": "Camera Height"
    },
    {
      "id": "composition",
      "label": "Composition"
    }
  ],
  "quickFramingIds": [
    "size-ws",
    "size-ms",
    "size-mcu",
    "size-cu",
    "size-insert",
    "comp-ots",
    "comp-pov",
    "ang-worms-eye",
    "ang-dutch-low"
  ],
  "angleCrossListIds": [
    "comp-ots",
    "comp-ots-low",
    "comp-ots-high",
    "comp-pov",
    "comp-low-3-4",
    "comp-high-3-4"
  ],
  "compositionSuggestions": [
    "Wide shot",
    "Medium shot",
    "Close-up",
    "Extreme close-up",
    "Over-the-shoulder (OTS)",
    "First-person POV",
    "Two-shot",
    "Profile face-off",
    "Symmetrical center",
    "Frame within a frame",
    "Leading lines",
    "Foreground peek",
    "Split depth",
    "Reflection surface",
    "Backlit silhouette",
    "Half-face close-up",
    "Eyes-only strip",
    "Low three-quarter",
    "High three-quarter",
    "Dutch tilt",
    "Bird's-eye top-down",
    "Worm's-eye low",
    "Macro detail insert"
  ],
  "framing": [
    {
      "id": "size-ews",
      "tab": "shot-size",
      "label": "Extreme Wide Shot",
      "shortCode": "EWS",
      "asset": "size-ews.webp",
      "says": "Vast architectural scale dwarfing an isolated figure.",
      "use": "Opening location geography, quiet beats, or spatial resets before closing in.",
      "cues": {
        "shot_size": "Extreme wide shot",
        "composition": "Extreme Wide Shot, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, straight-on frontal, wide-angle perspective",
        "depth_of_field": "Deep focus keeping foreground, midground, and distant space sharp"
      }
    },
    {
      "id": "size-ws",
      "tab": "shot-size",
      "label": "Wide Shot",
      "shortCode": "WS",
      "asset": "size-ws.webp",
      "says": "Clear spatial staging between figure, cover, and exits.",
      "use": "Establishing blocking, combat spacing, and movement trajectories.",
      "cues": {
        "shot_size": "Wide shot",
        "composition": "Wide Shot, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "size-fs",
      "tab": "shot-size",
      "label": "Full Shot",
      "shortCode": "FS",
      "asset": "size-fs.webp",
      "says": "Complete head-to-toe silhouette, posture, and footwork.",
      "use": "Character entrances, full-body combat stances, and costume silhouettes.",
      "cues": {
        "shot_size": "Full shot",
        "composition": "Full Shot, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "size-mws",
      "tab": "shot-size",
      "label": "Cowboy / Medium Wide",
      "shortCode": "MWS",
      "asset": "size-mws.webp",
      "says": "Ready-for-action tension balancing face, hands, and hip gear.",
      "use": "Standoffs, weapon draws, and decisive strides into danger.",
      "cues": {
        "shot_size": "Medium wide shot",
        "composition": "Cowboy / Medium Wide, rule-of-thirds placement with open look-room",
        "camera_position": "Shoulder-height slight low angle, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "size-ms",
      "tab": "shot-size",
      "label": "Medium Shot",
      "shortCode": "MS",
      "asset": "size-ms.webp",
      "says": "Conversational clarity uniting upper-body gesture and expression.",
      "use": "Active dialogue, hand gestures, and mid-range physical exchanges.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Medium Shot, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, three-quarter front, standard natural perspective"
      }
    },
    {
      "id": "size-mcu",
      "tab": "shot-size",
      "label": "Medium Close-Up",
      "shortCode": "MCU",
      "asset": "size-mcu.webp",
      "says": "Focused emotional attention with clear shoulder posture.",
      "use": "Key spoken turns, subtle shifts in resolve, and reaction holds.",
      "cues": {
        "shot_size": "Medium close-up",
        "composition": "Medium Close-Up, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, three-quarter front, standard natural perspective"
      }
    },
    {
      "id": "size-cu",
      "tab": "shot-size",
      "label": "Close-Up",
      "shortCode": "CU",
      "asset": "size-cu.webp",
      "says": "High emotional stakes and unmistakable facial intent.",
      "use": "Climactic realizations, quiet dread, and sharp reaction punctuation.",
      "cues": {
        "shot_size": "Close-up",
        "composition": "Close-Up, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, straight-on frontal, portrait telephoto compression"
      }
    },
    {
      "id": "size-ecu",
      "tab": "shot-size",
      "label": "Extreme Close-Up",
      "shortCode": "ECU",
      "asset": "size-ecu.webp",
      "says": "Raw sensory intensity isolated on eyes, jaw, or breath.",
      "use": "Split-second realizations, flinch beats, and razor-thin confrontation cuts.",
      "cues": {
        "shot_size": "Extreme close-up",
        "composition": "Extreme Close-Up, centered symmetrical composition",
        "camera_position": "Eye-level vantage, straight-on frontal, portrait telephoto compression",
        "depth_of_field": "Very shallow depth of field isolating the focal detail against a soft background"
      }
    },
    {
      "id": "size-eyes-strip",
      "tab": "shot-size",
      "label": "Eyes-Only Strip ECU",
      "shortCode": "EYES",
      "asset": "size-eyes-strip.webp",
      "says": "Razor-thin horizontal manga eye band locking onto gaze and resolve.",
      "use": "Split-second awareness, quiet warnings, glaring stare-downs, and thin horizontal strips.",
      "cues": {
        "shot_size": "Extreme close-up",
        "composition": "Eyes-Only Strip ECU, centered symmetrical composition",
        "camera_position": "Eye-level vantage, horizontal eye-band strip, portrait telephoto compression",
        "depth_of_field": "Very shallow depth of field isolating the focal detail against a soft background"
      }
    },
    {
      "id": "size-insert",
      "tab": "shot-size",
      "label": "Macro Detail / Prop Insert",
      "shortCode": "INS",
      "asset": "size-insert.webp",
      "says": "Tactile story clue isolating a single grip, switch, prop, or mark.",
      "use": "Neutral cutaway resets, mechanical triggers, weapon grips, and evidence beats.",
      "cues": {
        "shot_size": "Macro shot (detail insert)",
        "composition": "Macro Detail / Prop Insert, centered symmetrical composition",
        "camera_position": "Elevated high angle looking downward, straight-on frontal, portrait telephoto compression",
        "depth_of_field": "Very shallow depth of field isolating the focal detail against a soft background"
      }
    },
    {
      "id": "size-ground-insert",
      "tab": "shot-size",
      "label": "Ground / Footstep Insert",
      "shortCode": "FOOT",
      "asset": "size-ground-insert.webp",
      "says": "Floor-skimming detail cut isolating boots planting, skidding, or fallen debris.",
      "use": "Bracing weight, skid brakes, puddle splashes, and dropped props hitting concrete.",
      "cues": {
        "shot_size": "Macro shot (detail insert)",
        "composition": "Ground / Footstep Insert, centered symmetrical composition",
        "camera_position": "Ground-level vantage skimming the floor, straight-on frontal, standard natural perspective",
        "depth_of_field": "Very shallow depth of field isolating the focal detail against a soft background"
      }
    },
    {
      "id": "size-env-only",
      "tab": "shot-size",
      "label": "Environment / Landmark Plate",
      "shortCode": "ENV",
      "asset": "size-env-only.webp",
      "says": "Figure-free architectural or prop-in-space beat establishing mood and peril.",
      "use": "Overhead hazards, dripping railings, empty corridors, and atmospheric breathers.",
      "cues": {
        "shot_size": "Wide environment plate",
        "composition": "Environment / Landmark Plate, converging architectural leading lines",
        "camera_position": "Eye-level vantage, straight-on frontal, wide-angle perspective",
        "depth_of_field": "Deep focus keeping foreground, midground, and distant space sharp"
      }
    },
    {
      "id": "ang-eye",
      "tab": "angle-roll",
      "label": "Eye-Level",
      "shortCode": "EYE",
      "asset": "ang-eye.webp",
      "says": "Neutral, grounded parity between viewer and character.",
      "use": "Honest confrontation beats and calm baseline anchors between dramatic angles.",
      "cues": {
        "shot_size": "Medium close-up",
        "composition": "Eye-Level, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, straight-on frontal, standard natural perspective"
      }
    },
    {
      "id": "ang-birds-eye",
      "tab": "angle-roll",
      "label": "Bird's-Eye Top-Down",
      "shortCode": "BIRD",
      "asset": "ang-birds-eye.webp",
      "says": "Tactical omniscience, isolation, and graphic floor geometry.",
      "use": "Fight choreography maps, aftermath tableaus, and clean 180-degree axis resets.",
      "cues": {
        "shot_size": "Wide shot",
        "composition": "Bird's-Eye Top-Down, centered symmetrical composition",
        "camera_position": "Top-down bird's-eye view straight overhead, straight-on frontal, wide-angle perspective"
      }
    },
    {
      "id": "ang-worms-eye",
      "tab": "angle-roll",
      "label": "Worm's-Eye Extreme Low",
      "shortCode": "WORM",
      "asset": "ang-worms-eye.webp",
      "says": "Monumental dominance, looming threat, and explosive vertical impact.",
      "use": "Towering reveals, overhead leaps, and hero strike windups.",
      "cues": {
        "shot_size": "Full shot",
        "composition": "Worm's-Eye Extreme Low, converging architectural leading lines",
        "camera_position": "Extreme worm's-eye floor angle looking steeply upward, three-quarter front, wide-angle perspective"
      }
    },
    {
      "id": "ang-straight-up",
      "tab": "angle-roll",
      "label": "Straight-Up Nadir 90°",
      "shortCode": "UP90",
      "asset": "ang-straight-up.webp",
      "says": "Pure vertical upward gaze into ceiling machinery, drops, or open shaft heights.",
      "use": "Suspended loads swaying overhead, leaps down a shaft, and vertigo ceiling reveals.",
      "cues": {
        "shot_size": "Wide shot",
        "composition": "Straight-Up Nadir 90°, centered symmetrical composition",
        "camera_position": "Straight-up 90-degree nadir view looking vertically upward, straight-on frontal, wide-angle perspective"
      }
    },
    {
      "id": "ang-profile",
      "tab": "angle-roll",
      "label": "Side Profile 90°",
      "shortCode": "PROF",
      "asset": "ang-profile.webp",
      "says": "Graphic silhouette clarity and tense forward-looking resolve.",
      "use": "Brief contemplative pauses or razor-sharp directional gaze cuts.",
      "cues": {
        "shot_size": "Medium close-up",
        "composition": "Side Profile 90°, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, 90-degree side profile, standard natural perspective"
      }
    },
    {
      "id": "ang-three-quarter",
      "tab": "angle-roll",
      "label": "Three-Quarter 40°",
      "shortCode": "3/4",
      "asset": "ang-three-quarter.webp",
      "says": "Dimensional facial modeling with clear directional gaze and Z-depth.",
      "use": "Primary storytelling workhorse for both dialogue and kinetic staging.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Three-Quarter 40°, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "ang-behind",
      "tab": "angle-roll",
      "label": "From Behind 180°",
      "shortCode": "BACK",
      "asset": "ang-behind.webp",
      "says": "Mystery, anticipation, and shared threshold into the space ahead.",
      "use": "Entering unknown corridors, concealed expressions, and silhouette leads.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "From Behind 180°, centered symmetrical composition",
        "camera_position": "Eye-level vantage, directly behind subject, natural wide-normal perspective"
      }
    },
    {
      "id": "ang-dutch-low",
      "tab": "angle-roll",
      "label": "Dutch & Low",
      "shortCode": "DTCH",
      "asset": "ang-dutch-low.webp",
      "says": "Unstable psychological fracture colliding with raw physical force.",
      "use": "Ambush jolts, disorientation, staggering impacts, and rising panic.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Dutch & Low, short-sided framing crowding gaze against near edge",
        "camera_position": "Low angle looking upward, three-quarter front, tilted 20-degree Dutch roll, wide-angle perspective"
      }
    },
    {
      "id": "ang-dutch-high",
      "tab": "angle-roll",
      "label": "Dutch & High",
      "shortCode": "DTCH-H",
      "asset": "ang-dutch-high.webp",
      "says": "Canted downward vertigo pitching the floor diagonally beneath a staggered figure.",
      "use": "Stairwell vaults, knockdowns, loss of balance, and collapsing spatial control.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Dutch & High, short-sided framing crowding gaze against near edge",
        "camera_position": "Elevated high angle looking downward, three-quarter front, tilted 20-degree Dutch roll, wide-angle perspective"
      }
    },
    {
      "id": "ang-upside-down",
      "tab": "angle-roll",
      "label": "Upside-Down 180°",
      "shortCode": "INV",
      "asset": "ang-upside-down.webp",
      "says": "Total sensory inversion, vertigo, or world-turning shock.",
      "use": "Mid-air flips, sudden knockdowns, or surreal perception breaks.",
      "cues": {
        "shot_size": "Medium close-up",
        "composition": "Upside-Down 180°, centered symmetrical composition",
        "camera_position": "Eye-level vantage, straight-on frontal, tilted 180-degree Dutch roll, natural wide-normal perspective"
      }
    },
    {
      "id": "ang-high-2-3",
      "tab": "angle-roll",
      "label": "High Angle 2/3",
      "shortCode": "HIGH",
      "asset": "ang-high-2-3.webp",
      "says": "Vulnerability, pressure, and clear spatial context beneath the figure.",
      "use": "Cornered characters, aftermath beats, and downward stair or alley drops.",
      "cues": {
        "shot_size": "Full shot",
        "composition": "High Angle 2/3, rule-of-thirds placement with open look-room",
        "camera_position": "Elevated high angle looking downward, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "lens-super-wide-14",
      "tab": "lens-perspective",
      "label": "Super Wide 14mm",
      "shortCode": "14MM",
      "asset": "lens-super-wide-14.webp",
      "says": "Expansive architectural sweep with aggressive leaning verticals.",
      "use": "Dynamic sprints through tight halls and looming environment reveals.",
      "cues": {
        "shot_size": "Wide shot",
        "composition": "Super Wide 14mm, converging architectural leading lines",
        "camera_position": "Low angle looking upward, three-quarter front, ultra-wide perspective",
        "depth_of_field": "Deep focus keeping foreground, midground, and distant space sharp"
      }
    },
    {
      "id": "lens-ultra-wide-cu-10",
      "tab": "lens-perspective",
      "label": "Ultra-Wide CU 10mm",
      "shortCode": "10CU",
      "asset": "lens-ultra-wide-cu-10.webp",
      "says": "Claustrophobic dread and manic close-quarters distortion.",
      "use": "Panic spikes, manic confrontations, and jarring close-range intimidation.",
      "cues": {
        "shot_size": "Close-up",
        "composition": "Ultra-Wide CU 10mm, centered symmetrical composition",
        "camera_position": "Shoulder-height slight low angle, straight-on frontal, ultra-wide perspective",
        "depth_of_field": "Deep focus keeping foreground, midground, and distant space sharp"
      }
    },
    {
      "id": "lens-fisheye-8",
      "tab": "lens-perspective",
      "label": "Fisheye 8mm",
      "shortCode": "8FE",
      "asset": "lens-fisheye-8.webp",
      "says": "Hyper-stylized barrel warp radiating raw street-graphic energy.",
      "use": "Explosive lunges, looming foreground fists, and hyper-kinetic impact panels.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Fisheye 8mm, centered symmetrical composition",
        "camera_position": "Eye-level vantage, straight-on frontal, extreme fisheye perspective",
        "depth_of_field": "Deep focus keeping foreground, midground, and distant space sharp"
      }
    },
    {
      "id": "lens-fisheye-low-8",
      "tab": "lens-perspective",
      "label": "Fisheye Low 8mm",
      "shortCode": "8LOW",
      "asset": "lens-fisheye-low-8.webp",
      "says": "Towering foreshortened impact bending the whole room upward.",
      "use": "Signature combat strikes, vaulting kicks, and dominant power entrances.",
      "cues": {
        "shot_size": "Full shot",
        "composition": "Fisheye Low 8mm, converging architectural leading lines",
        "camera_position": "Extreme worm's-eye floor angle looking steeply upward, three-quarter front, tilted 12-degree Dutch roll, extreme fisheye perspective",
        "depth_of_field": "Deep focus keeping foreground, midground, and distant space sharp"
      }
    },
    {
      "id": "lens-peephole-5",
      "tab": "lens-perspective",
      "label": "Peephole 5mm",
      "shortCode": "5PH",
      "asset": "lens-peephole-5.webp",
      "says": "Paranoid threshold scrutiny warped inside an oppressive circular edge.",
      "use": "Doorway arrivals, unseen watchers, and claustrophobic suspense beats.",
      "cues": {
        "shot_size": "Medium close-up",
        "composition": "Peephole 5mm, architectural frame-within-a-frame",
        "camera_position": "Eye-level vantage, straight-on frontal, extreme fisheye perspective",
        "depth_of_field": "Deep focus keeping foreground, midground, and distant space sharp"
      }
    },
    {
      "id": "lens-security-12",
      "tab": "lens-perspective",
      "label": "Surveillance High 12mm",
      "shortCode": "12OV",
      "asset": "lens-security-12.webp",
      "says": "Cold detached observation pinning characters inside a clinical room.",
      "use": "Corridor ambushes, institutional interiors, and trapped-space reveals.",
      "cues": {
        "shot_size": "Wide shot",
        "composition": "Surveillance High 12mm, architectural frame-within-a-frame",
        "camera_position": "Steep overhead angle looking down, three-quarter front, ultra-wide perspective",
        "depth_of_field": "Deep focus keeping foreground, midground, and distant space sharp"
      }
    },
    {
      "id": "lens-foreshortened-strike",
      "tab": "lens-perspective",
      "label": "Foreshortened Strike Wide",
      "shortCode": "STRK",
      "asset": "lens-foreshortened-strike.webp",
      "says": "Explosive manga lunge driving a giant foreground fist, boot, or weapon straight toward the viewer.",
      "use": "Punch impacts, lunging kicks, weapon swings, and sudden grabs breaking the fourth wall.",
      "cues": {
        "shot_size": "Full shot",
        "composition": "Foreshortened Strike Wide, converging architectural leading lines",
        "camera_position": "Low angle looking upward, foreshortened lunge straight toward lens, tilted 10-degree Dutch roll, wide-angle perspective"
      }
    },
    {
      "id": "lens-long-135",
      "tab": "lens-perspective",
      "label": "Long Lens 135mm",
      "shortCode": "135T",
      "asset": "lens-long-135.webp",
      "says": "Compressed planes stacking foreground danger right onto the subject.",
      "use": "Stalking tension, crowded corridors, and isolated distant silhouettes.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Long Lens 135mm, rule-of-thirds placement with open look-room",
        "camera_position": "Eye-level vantage, three-quarter front, long telephoto compression",
        "depth_of_field": "Shallow telephoto depth of field compressing and softening the background"
      }
    },
    {
      "id": "lens-tele-cu-200",
      "tab": "lens-perspective",
      "label": "Telephoto CU 200mm",
      "shortCode": "200C",
      "asset": "lens-tele-cu-200.webp",
      "says": "Razor-thin focal plane isolating quiet grief or sniper-like focus.",
      "use": "Silent emotional pivots, distant eavesdropping, and flattened background tension.",
      "cues": {
        "shot_size": "Close-up",
        "composition": "Telephoto CU 200mm, short-sided framing crowding gaze against near edge",
        "camera_position": "Eye-level vantage, three-quarter front, long telephoto compression",
        "depth_of_field": "Shallow telephoto depth of field compressing and softening the background"
      }
    },
    {
      "id": "height-ground",
      "tab": "camera-height",
      "label": "Ground-Level",
      "shortCode": "GRND",
      "asset": "height-ground.webp",
      "says": "Visceral floor-plane immediacy emphasizing weight, debris, and speed.",
      "use": "Sliding impacts, downed fighters looking up, and heavy footfalls across puddles.",
      "cues": {
        "shot_size": "Full shot",
        "composition": "Ground-Level, converging architectural leading lines",
        "camera_position": "Ground-level vantage skimming the floor, three-quarter front, wide-angle perspective"
      }
    },
    {
      "id": "height-knee",
      "tab": "camera-height",
      "label": "Knee-Level",
      "shortCode": "KNEE",
      "asset": "height-knee.webp",
      "says": "Kinetic forward stride giving figures crisp athletic elevation.",
      "use": "Approach walks, chase starts, and low-slung tactical movement.",
      "cues": {
        "shot_size": "Full shot",
        "composition": "Knee-Level, rule-of-thirds placement with open look-room",
        "camera_position": "Knee-level low angle looking upward, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "height-hip",
      "tab": "camera-height",
      "label": "Hip-Level",
      "shortCode": "HIP",
      "asset": "height-hip.webp",
      "says": "Classic standoff poise linking hand readiness with resolute stance.",
      "use": "Draw moments, tense walk-ups, and mid-range physical face-offs.",
      "cues": {
        "shot_size": "Medium wide shot",
        "composition": "Hip-Level, rule-of-thirds placement with open look-room",
        "camera_position": "Hip-level vantage, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "height-shoulder",
      "tab": "camera-height",
      "label": "Shoulder / Slight Low",
      "shortCode": "SHLD",
      "asset": "height-shoulder.webp",
      "says": "Subtle heroic stature without theatrical exaggeration.",
      "use": "Quiet determination, moral turning points, and composed leadership beats.",
      "cues": {
        "shot_size": "Medium close-up",
        "composition": "Shoulder / Slight Low, rule-of-thirds placement with open look-room",
        "camera_position": "Shoulder-height slight low angle, three-quarter front, standard natural perspective"
      }
    },
    {
      "id": "height-over-head",
      "tab": "camera-height",
      "label": "Over-the-Head High",
      "shortCode": "OVHD",
      "asset": "height-over-head.webp",
      "says": "Pressurized downward weight isolating the subject against the floor.",
      "use": "Exhaustion beats, tactical encirclement, and ominous downward reveals.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Over-the-Head High, centered symmetrical composition",
        "camera_position": "Steep overhead angle looking down, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "comp-high-3-4",
      "tab": "composition",
      "label": "High Three-Quarter",
      "shortCode": "H3/4",
      "asset": "comp-high-3-4.webp",
      "says": "Dimensional downward scrutiny exposing both expression and escape paths.",
      "use": "Tense pursuits, outnumbered beats, and layered architectural drops.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "High Three-Quarter, rule-of-thirds placement with open look-room",
        "camera_position": "Elevated high angle looking downward, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "comp-low-3-4",
      "tab": "composition",
      "label": "Low Three-Quarter",
      "shortCode": "L3/4",
      "asset": "comp-low-3-4.webp",
      "says": "Commanding diagonal silhouette surging forward in Z-depth.",
      "use": "Heroic counters, advancing adversaries, and high-momentum action panels.",
      "cues": {
        "shot_size": "Medium wide shot",
        "composition": "Low Three-Quarter, rule-of-thirds placement with open look-room",
        "camera_position": "Low angle looking upward, three-quarter front, wide-angle perspective"
      }
    },
    {
      "id": "comp-symmetrical",
      "tab": "composition",
      "label": "Symmetrical Center",
      "shortCode": "SYM",
      "asset": "comp-symmetrical.webp",
      "says": "Inevitable formal confrontation locked onto the center axis.",
      "use": "Thresholds, boss reveals, stark stillness, and architectural corridors.",
      "cues": {
        "shot_size": "Full shot",
        "composition": "Symmetrical Center, centered symmetrical composition",
        "camera_position": "Eye-level vantage, straight-on frontal, natural wide-normal perspective"
      }
    },
    {
      "id": "comp-frame-in-frame",
      "tab": "composition",
      "label": "Frame Within a Frame",
      "shortCode": "FRAM",
      "asset": "comp-frame-in-frame.webp",
      "says": "Boxed-in isolation or voyeuristic threshold framing through architecture.",
      "use": "Doorways, broken windows, railings, and eavesdropping tension.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Frame Within a Frame, architectural frame-within-a-frame",
        "camera_position": "Eye-level vantage, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "comp-foreground-peek",
      "tab": "composition",
      "label": "Foreground Obstacle Peek",
      "shortCode": "PEEK",
      "asset": "comp-foreground-peek.webp",
      "says": "Asymmetric dark foreground cover masking one frame edge while spying on the action beyond.",
      "use": "Weaving around pillars, stalking past pipe-racks, ambush sightlines, and tense eavesdropping.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Foreground Obstacle Peek, asymmetric dark foreground obstacle peek",
        "camera_position": "Eye-level vantage, three-quarter front, standard natural perspective"
      }
    },
    {
      "id": "comp-leading-lines",
      "tab": "composition",
      "label": "Leading Lines",
      "shortCode": "LEAD",
      "asset": "comp-leading-lines.webp",
      "says": "Magnetic visual pull driving the reader eye straight to the focal beat.",
      "use": "Hallway charges, stairwells, rails, and rapid panel-to-panel eye guidance.",
      "cues": {
        "shot_size": "Wide shot",
        "composition": "Leading Lines, converging architectural leading lines",
        "camera_position": "Low angle looking upward, three-quarter rear, wide-angle perspective"
      }
    },
    {
      "id": "comp-slight-low-cu",
      "tab": "composition",
      "label": "Slight Low Close-Up",
      "shortCode": "SLCU",
      "asset": "comp-slight-low-cu.webp",
      "says": "Resolute, iconic portrait dignity with razor facial clarity.",
      "use": "Vows, quiet defiance, and memorable climactic character holds.",
      "cues": {
        "shot_size": "Close-up",
        "composition": "Slight Low Close-Up, rule-of-thirds placement with open look-room",
        "camera_position": "Shoulder-height slight low angle, three-quarter front, portrait telephoto compression"
      }
    },
    {
      "id": "comp-half-face",
      "tab": "composition",
      "label": "Half-Face Edge Close-Up",
      "shortCode": "HALF",
      "asset": "comp-half-face.webp",
      "says": "Split psychological tension anchoring half a face on one border against stark empty space.",
      "use": "Internal dread, split-identity beats, unspoken doubts, and vertical manga strips.",
      "cues": {
        "shot_size": "Close-up",
        "composition": "Half-Face Edge Close-Up, short-sided framing crowding gaze against near edge",
        "camera_position": "Eye-level vantage, half-face vertical edge split, portrait telephoto compression"
      }
    },
    {
      "id": "comp-ots",
      "tab": "composition",
      "label": "Over-the-Shoulder (OTS)",
      "shortCode": "OTS",
      "asset": "comp-ots.webp",
      "says": "Immediate two-character spatial relationship anchored by foreground depth.",
      "use": "Face-offs, charged dialogue, and shot/reverse-shot confrontation pairs.",
      "cues": {
        "shot_size": "Medium close-up",
        "composition": "Over-the-Shoulder (OTS), balanced two-shot staging",
        "camera_position": "Eye-level vantage, over-the-shoulder past foreground shoulder, standard natural perspective",
        "depth_of_field": "Shallow focus keeping the distant subject crisp while the foreground shoulder softens"
      }
    },
    {
      "id": "comp-ots-low",
      "tab": "composition",
      "label": "Low Over-the-Shoulder",
      "shortCode": "OTS-L",
      "asset": "comp-ots-low.webp",
      "says": "Looking sharply upward past a near shoulder so the opponent beyond towers imposingly.",
      "use": "Intimidating height contrast, downed fighters looking up, and rising boss confrontations.",
      "cues": {
        "shot_size": "Medium close-up",
        "composition": "Low Over-the-Shoulder, balanced two-shot staging",
        "camera_position": "Low angle looking upward, over-the-shoulder past foreground shoulder, natural wide-normal perspective",
        "depth_of_field": "Shallow focus keeping the distant subject crisp while the foreground shoulder softens"
      }
    },
    {
      "id": "comp-ots-high",
      "tab": "composition",
      "label": "High Over-the-Shoulder",
      "shortCode": "OTS-H",
      "asset": "comp-ots-high.webp",
      "says": "Looking steeply downward past a near shoulder from an elevated vantage onto the target below.",
      "use": "Catwalk or balcony observation, tactical stalking from above, and vertical drop setups.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "High Over-the-Shoulder, balanced two-shot staging",
        "camera_position": "Elevated high angle looking downward, over-the-shoulder past foreground shoulder, natural wide-normal perspective",
        "depth_of_field": "Shallow focus keeping the distant subject crisp while the foreground shoulder softens"
      }
    },
    {
      "id": "comp-pov",
      "tab": "composition",
      "label": "First-Person POV",
      "shortCode": "POV",
      "asset": "comp-pov.webp",
      "says": "Direct visceral immersion putting the reader inside the character sightline.",
      "use": "Incoming strikes, key clues spotted in hand, and shocking reveals.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "First-Person POV, centered symmetrical composition",
        "camera_position": "Eye-level vantage, first-person subjective POV, wide-angle perspective"
      }
    },
    {
      "id": "comp-two-shot",
      "tab": "composition",
      "label": "Two-Shot Balanced",
      "shortCode": "2SH",
      "asset": "comp-two-shot.webp",
      "says": "Dual-figure staging uniting body posture, physical gap, and tension in one plane.",
      "use": "Dialogue exchanges, tense alliances, and mid-range clinch or standoff spacing.",
      "cues": {
        "shot_size": "Medium wide shot",
        "composition": "Two-Shot Balanced, balanced two-shot staging",
        "camera_position": "Eye-level vantage, three-quarter front, natural wide-normal perspective"
      }
    },
    {
      "id": "comp-faceoff",
      "tab": "composition",
      "label": "Profile Face-Off",
      "shortCode": "FACE",
      "asset": "comp-faceoff.webp",
      "says": "Iconic manga standoff locking two opposing close profiles nose-to-nose across a tense gap.",
      "use": "Pre-clash staredowns, ideological confrontations, and decisive verbal challenges.",
      "cues": {
        "shot_size": "Close-up",
        "composition": "Profile Face-Off, opposing side-profile face-off across central gap",
        "camera_position": "Eye-level vantage, 90-degree side profile, portrait telephoto compression"
      }
    },
    {
      "id": "comp-split-depth",
      "tab": "composition",
      "label": "Foreground / Background Split",
      "shortCode": "SPLT",
      "asset": "comp-split-depth.webp",
      "says": "Deep-focus layered staging pairing a looming foreground element with a crisp distant subject.",
      "use": "Threat-and-target reveals, weapon foreground with opponent behind, and simultaneous dual action.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Foreground / Background Split, deep split-depth foreground and background staging",
        "camera_position": "Eye-level vantage, three-quarter front, natural wide-normal perspective",
        "depth_of_field": "Deep split-diopter focus keeping looming foreground and distant subject crisp"
      }
    },
    {
      "id": "comp-reflection",
      "tab": "composition",
      "label": "Reflection Surface",
      "shortCode": "REFL",
      "asset": "comp-reflection.webp",
      "says": "Indirect noir framing revealing a character or threat mirrored across water, glass, or steel.",
      "use": "Psychological fracture, mirror identity swaps, flooded puddles, and blade-glint reveals.",
      "cues": {
        "shot_size": "Medium close-up",
        "composition": "Reflection Surface, architectural frame-within-a-frame",
        "camera_position": "Elevated high angle looking downward, reflected across surface, standard natural perspective"
      }
    },
    {
      "id": "comp-silhouette",
      "tab": "composition",
      "label": "Backlit Silhouette",
      "shortCode": "SILH",
      "asset": "comp-silhouette.webp",
      "says": "High-contrast pure black figure silhouette carved starkly against blinding white backlight.",
      "use": "Ominous arrivals, doorway reveals, threat projections, and stark aftermath holds.",
      "cues": {
        "shot_size": "Full shot",
        "composition": "Backlit Silhouette, centered symmetrical composition",
        "camera_position": "Shoulder-height slight low angle, backlit graphic silhouette, natural wide-normal perspective"
      }
    },
    {
      "id": "comp-enclosure",
      "tab": "composition",
      "label": "Enclosure / Trunk Upward",
      "shortCode": "ENCL",
      "asset": "comp-enclosure.webp",
      "says": "Trapped upward revelation framed by dark surrounding interior edges.",
      "use": "Opening hatches, lockers, shafts, or looming figures peering down inside.",
      "cues": {
        "shot_size": "Medium shot",
        "composition": "Enclosure / Trunk Upward, architectural frame-within-a-frame",
        "camera_position": "Extreme worm's-eye floor angle looking steeply upward, from inside enclosure looking out past dark edges, wide-angle perspective"
      }
    }
  ],
  "movementTabs": [
    {
      "id": "linear",
      "label": "Push & Track"
    },
    {
      "id": "vertical-aerial",
      "label": "Rise & Aerial"
    },
    {
      "id": "arcs-paths",
      "label": "Arcs & Paths"
    },
    {
      "id": "head-rotation",
      "label": "Pan, Tilt & Roll"
    },
    {
      "id": "optical-rigs",
      "label": "Optical, Feel & Rigs"
    }
  ],
  "quickMovementIds": [
    "move-static",
    "move-push-pull",
    "move-side-track",
    "move-arc-180",
    "move-vertical-arc",
    "move-crane",
    "move-fpv",
    "move-handheld"
  ],
  "comboRecipes": [
    {
      "id": "combo-rising-spiral",
      "label": "Rising Spiral",
      "group": "classic",
      "says": "Circling hero ascent unveiling the surrounding scale.",
      "primary": { "movementId": "move-orbit-360", "variantId": "orbit-cw" },
      "secondary": { "movementId": "move-crane", "variantId": "crane-up" },
      "speed": "slow",
      "amplitude": "large"
    },
    {
      "id": "combo-backward-orbit",
      "label": "Backward Orbit",
      "group": "classic",
      "says": "Helical outward spiral widening isolation around the subject.",
      "primary": { "movementId": "move-orbit-360", "variantId": "orbit-cw" },
      "secondary": { "movementId": "move-push-pull", "variantId": "pull-out" },
      "speed": "slow",
      "amplitude": "normal"
    },
    {
      "id": "combo-inward-spiral",
      "label": "Inward Spiral",
      "group": "classic",
      "says": "Tightening helical coil closing in on a peak confrontation.",
      "primary": { "movementId": "move-orbit-360", "variantId": "orbit-ccw" },
      "secondary": { "movementId": "move-push-pull", "variantId": "push-in" },
      "speed": "normal",
      "amplitude": "normal"
    },
    {
      "id": "combo-overhead-spin",
      "label": "Overhead Spin",
      "group": "classic",
      "says": "Top-down aerial vantage rotating smoothly around the vertical axis.",
      "primary": { "movementId": "move-drone", "variantId": "drone-top" },
      "secondary": { "movementId": "move-roll", "variantId": "roll-cw" },
      "speed": "slow",
      "amplitude": "normal"
    },
    {
      "id": "combo-pull-pan-reveal",
      "label": "Pull-Pan Reveal",
      "group": "classic",
      "says": "Retreating dolly sweeping sideways to uncover an off-screen reveal.",
      "primary": { "movementId": "move-push-pull", "variantId": "pull-out" },
      "secondary": { "movementId": "move-pan", "variantId": "pan-left" },
      "speed": "slow",
      "amplitude": "normal"
    },
    {
      "id": "combo-hero-push-tilt",
      "label": "Hero Push-Tilt",
      "group": "classic",
      "says": "Approaching dolly tilting upward into monumental stature.",
      "primary": { "movementId": "move-push-pull", "variantId": "push-in" },
      "secondary": { "movementId": "move-tilt", "variantId": "tilt-up" },
      "speed": "slow",
      "amplitude": "normal"
    },
    {
      "id": "combo-parallax-tower",
      "label": "Parallax Tower",
      "group": "classic",
      "says": "Diagonal sideways-and-upward climb maximizing architectural parallax.",
      "primary": { "movementId": "move-side-track", "variantId": "truck-right" },
      "secondary": { "movementId": "move-pedestal", "variantId": "ped-up" },
      "speed": "slow",
      "amplitude": "normal"
    },
    {
      "id": "combo-zero-g-drift",
      "label": "Zero-G Drift",
      "group": "weird",
      "says": "Weightless floating drift slowly banking the horizon.",
      "primary": { "movementId": "move-push-pull", "variantId": "pull-out" },
      "secondary": { "movementId": "move-roll", "variantId": "roll-cw" },
      "speed": "slow",
      "amplitude": "small"
    },
    {
      "id": "combo-acrobatic-fpv",
      "label": "Acrobatic FPV",
      "group": "weird",
      "says": "High-speed FPV weave twisting through a full barrel roll.",
      "primary": { "movementId": "move-fpv", "variantId": "fpv" },
      "secondary": { "movementId": "move-roll", "variantId": "barrel" },
      "speed": "fast",
      "amplitude": "large"
    },
    {
      "id": "combo-psychedelic-vertigo",
      "label": "Psychedelic Vertigo",
      "group": "weird",
      "says": "Warping Vertigo perspective tilt-rolling into psychological dread.",
      "primary": { "movementId": "move-dolly-zoom", "variantId": "dz-in" },
      "secondary": { "movementId": "move-roll", "variantId": "roll-cw" },
      "speed": "slow",
      "amplitude": "normal"
    },
    {
      "id": "combo-gritty-chase",
      "label": "Gritty Chase",
      "group": "weird",
      "says": "Road-skimming pursuit energized with raw handheld tremor.",
      "primary": { "movementId": "move-low-chase", "variantId": "low-chase" },
      "secondary": { "movementId": "move-handheld", "variantId": "shake-slight" },
      "speed": "fast",
      "amplitude": "large"
    },
    {
      "id": "combo-bullet-time-rise",
      "label": "Bullet-Time Rise",
      "group": "weird",
      "says": "Frozen-time orbital arc lifting dramatically upward on a crane.",
      "primary": { "movementId": "move-bullet-time", "variantId": "bullet-left" },
      "secondary": { "movementId": "move-crane", "variantId": "crane-up" },
      "speed": "normal",
      "amplitude": "large"
    }
  ],
  "movements": [
    {
      "id": "move-static",
      "tab": "linear",
      "axes": ["lock"],
      "shortCode": "LOCK",
      "label": "Static / Locked-Off",
      "asset": "move-static.gif",
      "says": "Camera stays motionless so acting, silhouette, and environment carry the beat.",
      "use": "Quiet tension, crisp graphic holds, dialogue locks.",
      "defaultVariant": "static",
      "variants": [
        {
          "id": "static",
          "label": "Static Shot",
          "cues": {
            "camera_movement": "Static Shot",
            "camera_direction": ""
          }
        }
      ]
    },
    {
      "id": "move-push-pull",
      "tab": "linear",
      "axes": ["z_depth"],
      "shortCode": "DOLLY",
      "label": "Push / Pull (Dolly)",
      "asset": "move-push-pull.gif",
      "says": "Physical travel toward or away from subject with natural spatial parallax.",
      "use": "Rising intensity, realization, or opening out to reveal aftermath.",
      "defaultVariant": "push-in",
      "variants": [
        {
          "id": "push-in",
          "label": "Push In",
          "cues": {
            "camera_movement": "Push In",
            "camera_direction": "Forward toward subject"
          }
        },
        {
          "id": "pull-out",
          "label": "Pull Out",
          "cues": {
            "camera_movement": "Pull Out",
            "camera_direction": "Backward away from subject"
          }
        }
      ]
    },
    {
      "id": "move-backward-track",
      "tab": "linear",
      "axes": ["z_depth"],
      "shortCode": "LEAD",
      "label": "Backward Tracking",
      "asset": "move-backward-track.gif",
      "says": "Camera glides backward ahead of advancing subjects to hold frontal momentum.",
      "use": "Purposeful walks, duo conversations moving forward, tense approach.",
      "defaultVariant": "back-track",
      "variants": [
        {
          "id": "back-track",
          "label": "Backward Tracking",
          "cues": {
            "camera_movement": "Backward Tracking",
            "camera_direction": "Pulling backward ahead of advancing subject"
          }
        },
        {
          "id": "follow-track",
          "label": "Follow Tracking",
          "cues": {
            "camera_movement": "Follow Tracking",
            "camera_direction": "Gliding forward behind moving subject"
          }
        }
      ]
    },
    {
      "id": "move-ground-skim",
      "tab": "linear",
      "axes": ["z_depth"],
      "shortCode": "SKIM",
      "label": "Low Ground Skim",
      "asset": "move-ground-skim.gif",
      "says": "Floor-hugging forward or backward glide skimming inches above pavement, water, or terrain.",
      "use": "High-speed momentum, ominous approaches, and dramatic foreground surface parallax.",
      "defaultVariant": "skim-forward",
      "variants": [
        {
          "id": "skim-forward",
          "label": "Ground Skim Forward",
          "cues": {
            "camera_movement": "Ground Skim Forward",
            "camera_direction": "Low floor-skimming glide pushing forward inches above the ground"
          },
          "rigPosition": "Low ground-level vantage skimming inches above the surface"
        },
        {
          "id": "skim-back",
          "label": "Ground Skim Back",
          "cues": {
            "camera_movement": "Ground Skim Backward",
            "camera_direction": "Low floor-skimming glide pulling backward inches above the ground"
          },
          "rigPosition": "Low ground-level vantage skimming inches above the surface"
        }
      ]
    },
    {
      "id": "move-push-past",
      "tab": "linear",
      "axes": ["z_depth"],
      "shortCode": "PAST",
      "label": "Push Past / Through",
      "asset": "move-push-past.gif",
      "says": "Forward glide grazing closely past a foreground pillar, doorway, or object into the scene.",
      "use": "Threshold entrances, spatial reveals, and motivated cutless transitions.",
      "defaultVariant": "push-past",
      "variants": [
        {
          "id": "push-past",
          "label": "Push Past",
          "cues": {
            "camera_movement": "Push Past",
            "camera_direction": "Forward glide grazing closely past a foreground edge into the open space beyond"
          }
        },
        {
          "id": "push-through",
          "label": "Push Through",
          "cues": {
            "camera_movement": "Push Through",
            "camera_direction": "Forward pass threading cleanly through a doorway, window, or narrow gap"
          }
        }
      ]
    },
    {
      "id": "move-side-track",
      "tab": "linear",
      "axes": ["x_lateral"],
      "shortCode": "SIDE",
      "label": "Side Tracking / Truck",
      "asset": "move-side-track.gif",
      "says": "Matched-speed lateral camera glide parallel to moving subjects with foreground parallax.",
      "use": "Walking conversations, chases, and passing architectural columns.",
      "defaultVariant": "side-track",
      "variants": [
        {
          "id": "side-track",
          "label": "Side Tracking",
          "cues": {
            "camera_movement": "Side Tracking",
            "camera_direction": "Lateral parallel tracking alongside moving subject"
          }
        },
        {
          "id": "truck-left",
          "label": "Truck Left",
          "cues": {
            "camera_movement": "Truck Left",
            "camera_direction": "Lateral slide left"
          }
        },
        {
          "id": "truck-right",
          "label": "Truck Right",
          "cues": {
            "camera_movement": "Truck Right",
            "camera_direction": "Lateral slide right"
          }
        },
        {
          "id": "tracking",
          "label": "Tracking Shot",
          "cues": {
            "camera_movement": "Tracking Shot",
            "camera_direction": "Matched-speed travel following subject"
          }
        }
      ]
    },
    {
      "id": "move-lateral-reveal",
      "tab": "linear",
      "axes": ["x_lateral"],
      "shortCode": "REVEAL",
      "label": "Lateral Wipe Reveal",
      "asset": "move-lateral-reveal.gif",
      "says": "Sideways truck sliding out from behind a foreground wall or pillar to unveil the subject.",
      "use": "Dramatic subject entrances, eavesdropping reveals, and wipe-motivated bridge joins.",
      "defaultVariant": "reveal-left",
      "variants": [
        {
          "id": "reveal-left",
          "label": "Lateral Reveal Left",
          "cues": {
            "camera_movement": "Lateral Reveal Left",
            "camera_direction": "Sideways slide left emerging from behind a foreground obstacle to reveal the subject"
          }
        },
        {
          "id": "reveal-right",
          "label": "Lateral Reveal Right",
          "cues": {
            "camera_movement": "Lateral Reveal Right",
            "camera_direction": "Sideways slide right emerging from behind a foreground obstacle to reveal the subject"
          }
        }
      ]
    },
    {
      "id": "move-counter-motion",
      "tab": "linear",
      "axes": ["x_lateral", "z_depth"],
      "shortCode": "CNTR",
      "label": "Counter-Motion Pass",
      "asset": "move-counter-motion.gif",
      "says": "Camera glides opposite the subject's travel path, amplifying speed and opposing parallax.",
      "use": "Cross-path encounters, passing vehicles, emotional departures, and kinetic tension.",
      "defaultVariant": "counter-pass",
      "variants": [
        {
          "id": "counter-pass",
          "label": "Counter-Motion Pass",
          "cues": {
            "camera_movement": "Counter-Motion",
            "camera_direction": "Gliding smoothly opposite the subject's motion to create strong opposing parallax"
          }
        },
        {
          "id": "counter-retreat",
          "label": "Counter-Motion Retreat",
          "cues": {
            "camera_movement": "Counter-Motion",
            "camera_direction": "Drifting backward as the subject moves away, widening the distance across the frame"
          }
        }
      ]
    },
    {
      "id": "move-pedestal",
      "tab": "vertical-aerial",
      "axes": ["y_vertical"],
      "shortCode": "PED",
      "label": "Pedestal",
      "asset": "move-pedestal.gif",
      "says": "Straight vertical elevator rise or drop while keeping horizon level.",
      "use": "Rising over a foreground obstacle or lowering cleanly to a crouched figure.",
      "defaultVariant": "ped-up",
      "variants": [
        {
          "id": "ped-up",
          "label": "Pedestal Up",
          "cues": {
            "camera_movement": "Pedestal Up",
            "camera_direction": "Straight vertical rise"
          }
        },
        {
          "id": "ped-down",
          "label": "Pedestal Down",
          "cues": {
            "camera_movement": "Pedestal Down",
            "camera_direction": "Straight vertical drop"
          }
        }
      ]
    },
    {
      "id": "move-crane",
      "tab": "vertical-aerial",
      "axes": ["y_vertical"],
      "shortCode": "CRANE",
      "label": "Crane",
      "asset": "move-crane.gif",
      "says": "Sweeping high jib arc descending into or rising out of a scene.",
      "use": "Grand arrival, opening a set, or lifting away on an ending beat.",
      "defaultVariant": "crane-down",
      "variants": [
        {
          "id": "crane-down",
          "label": "Crane Down",
          "cues": {
            "camera_movement": "Crane Down",
            "camera_direction": "Sweeping descent from high vantage down toward subject"
          },
          "rigPosition": "Elevated high jib vantage looking down"
        },
        {
          "id": "crane-up",
          "label": "Crane Up",
          "cues": {
            "camera_movement": "Crane Up",
            "camera_direction": "Sweeping ascent lifting away from subject to reveal scale"
          }
        }
      ]
    },
    {
      "id": "move-vertical-arc",
      "tab": "vertical-aerial",
      "axes": ["y_vertical", "pitch"],
      "shortCode": "V-ARC",
      "label": "Vertical Arc",
      "asset": "move-vertical-arc.gif",
      "says": "Overhead 90-degree top-down view curving smoothly down into eye-level framing.",
      "use": "Signature transitions from tactical map geometry straight into character intimacy.",
      "defaultVariant": "varc-down",
      "variants": [
        {
          "id": "varc-down",
          "label": "Vertical Arc Down",
          "cues": {
            "camera_movement": "Vertical Arc",
            "camera_direction": "Vertical overhead arc curving from top-down down to eye-level in front of subject"
          },
          "rigPosition": "Starting straight overhead before arcing to eye level"
        },
        {
          "id": "varc-up",
          "label": "Vertical Arc Up",
          "cues": {
            "camera_movement": "Vertical Arc",
            "camera_direction": "Vertical arc rising from eye-level up to top-down overhead"
          }
        }
      ]
    },
    {
      "id": "move-dive-swoop",
      "tab": "vertical-aerial",
      "axes": ["y_vertical", "z_depth"],
      "shortCode": "SWOOP",
      "label": "Dive / Swoop",
      "asset": "move-dive-swoop.gif",
      "says": "Steep aerial plunge or curving swoop skimming close past the subject.",
      "use": "Dramatic drop-ins, aerial strikes, sweeping elevation shifts.",
      "defaultVariant": "swoop",
      "variants": [
        {
          "id": "swoop",
          "label": "Swoop",
          "cues": {
            "camera_movement": "Swoop",
            "camera_direction": "Curving aerial swoop descending past and sweeping upward"
          },
          "rigPosition": "High elevated vantage swooping downward"
        },
        {
          "id": "dive",
          "label": "Dive",
          "cues": {
            "camera_movement": "Dive",
            "camera_direction": "Steep downward plunge toward the subject below"
          },
          "rigPosition": "High elevated vantage plunging downward"
        }
      ]
    },
    {
      "id": "move-drone",
      "tab": "vertical-aerial",
      "axes": ["x_lateral", "y_vertical", "z_depth"],
      "shortCode": "DRONE",
      "label": "Drone Aerial",
      "asset": "move-drone.gif",
      "says": "Soaring high-altitude aerial movement unveiling full geography.",
      "use": "Cityscape openers, road isolation, monumental scale reveals.",
      "defaultVariant": "drone-pull",
      "variants": [
        {
          "id": "drone-pull",
          "label": "Drone Pull-Up",
          "cues": {
            "camera_movement": "Drone Aerial",
            "camera_direction": "High aerial pull-up expanding across the landscape"
          },
          "rigPosition": "High aerial overhead vantage far above the scene"
        },
        {
          "id": "drone-fly",
          "label": "Drone Flyover",
          "cues": {
            "camera_movement": "Drone Aerial",
            "camera_direction": "High forward flyover sweeping across the environment"
          },
          "rigPosition": "High aerial elevated vantage gliding forward"
        },
        {
          "id": "drone-top",
          "label": "Drone Top-Down",
          "cues": {
            "camera_movement": "Drone Aerial",
            "camera_direction": "High top-down aerial glide directly overhead"
          },
          "rigPosition": "High top-down aerial overhead vantage"
        }
      ]
    },
    {
      "id": "move-fpv",
      "tab": "vertical-aerial",
      "axes": ["x_lateral", "y_vertical", "z_depth"],
      "shortCode": "FPV",
      "label": "FPV Flythrough",
      "asset": "move-fpv.gif",
      "says": "Fast banking agile drone weaving through columns, arches, or terrain.",
      "use": "High-energy location entrances, action pursuits, kinetic transitions.",
      "defaultVariant": "fpv",
      "variants": [
        {
          "id": "fpv",
          "label": "FPV Flythrough",
          "cues": {
            "camera_movement": "FPV Flythrough",
            "camera_direction": "Fast banking agile flight weaving through obstacles toward the subject"
          },
          "rigPosition": "Low agile flying vantage weaving through architectural space"
        }
      ]
    },
    {
      "id": "move-arc-180",
      "tab": "arcs-paths",
      "axes": ["x_lateral", "yaw"],
      "shortCode": "180°",
      "label": "180° Arc Shot",
      "asset": "move-arc-180.gif",
      "says": "Semicircular sweep curving smoothly around a subject or pair.",
      "use": "Hero reveals, emotional turns, dancing or standoff staging.",
      "defaultVariant": "arc-180",
      "variants": [
        {
          "id": "arc-180",
          "label": "180° Arc",
          "cues": {
            "camera_movement": "180° Arc",
            "camera_direction": "Semicircular 180-degree sweep curving around the subject"
          }
        },
        {
          "id": "arc-left",
          "label": "Arc Left",
          "cues": {
            "camera_movement": "Arc Shot",
            "camera_direction": "Curved arc circling left around the subject"
          }
        },
        {
          "id": "arc-right",
          "label": "Arc Right",
          "cues": {
            "camera_movement": "Arc Shot",
            "camera_direction": "Curved arc circling right around the subject"
          }
        }
      ]
    },
    {
      "id": "move-orbit-360",
      "tab": "arcs-paths",
      "axes": ["x_lateral", "yaw"],
      "shortCode": "360°",
      "label": "360° Orbit",
      "asset": "move-orbit-360.gif",
      "says": "Complete full-circle rotation orbiting around the subject.",
      "use": "Power-ups, climactic hero spins, total environment immersion.",
      "defaultVariant": "orbit-cw",
      "variants": [
        {
          "id": "orbit-cw",
          "label": "Orbit Clockwise",
          "cues": {
            "camera_movement": "Orbit",
            "camera_direction": "Full 360-degree clockwise rotation circling the subject"
          }
        },
        {
          "id": "orbit-ccw",
          "label": "Orbit Counterclockwise",
          "cues": {
            "camera_movement": "Orbit",
            "camera_direction": "Full 360-degree counterclockwise rotation circling the subject"
          }
        },
        {
          "id": "reverse-orbit",
          "label": "Reverse Orbit",
          "cues": {
            "camera_movement": "Reverse Orbit",
            "camera_direction": "360-degree counter-rotation orbiting opposite the subject's turn"
          }
        }
      ]
    },
    {
      "id": "move-bullet-time",
      "tab": "arcs-paths",
      "axes": ["x_lateral", "yaw"],
      "shortCode": "BULLET",
      "label": "Bullet Time Arc",
      "asset": "move-bullet-time.gif",
      "says": "Crisp orbital sweep curving around a frozen or ultra-slow-motion subject mid-action.",
      "use": "Peak impact freezes, suspended leaps, shattering debris, and heightened crisis beats.",
      "defaultVariant": "bullet-left",
      "variants": [
        {
          "id": "bullet-left",
          "label": "Bullet Time Left",
          "cues": {
            "camera_movement": "Bullet Time",
            "camera_direction": "Sweeping orbital arc circling left around the suspended ultra-slow-motion subject"
          }
        },
        {
          "id": "bullet-right",
          "label": "Bullet Time Right",
          "cues": {
            "camera_movement": "Bullet Time",
            "camera_direction": "Sweeping orbital arc circling right around the suspended ultra-slow-motion subject"
          }
        }
      ]
    },
    {
      "id": "move-s-curve",
      "tab": "arcs-paths",
      "axes": ["x_lateral", "z_depth"],
      "shortCode": "SCURV",
      "label": "S-Curve Glide",
      "asset": "move-s-curve.gif",
      "says": "Sinuous S-shaped gliding path weaving smoothly around foreground and midground staging.",
      "use": "Fluid choreography, ensemble staging, and dreamlike continuous single-take sweeps.",
      "defaultVariant": "s-curve-in",
      "variants": [
        {
          "id": "s-curve-in",
          "label": "S-Curve Forward",
          "cues": {
            "camera_movement": "S-Curve Glide",
            "camera_direction": "Sinuous S-shaped forward glide weaving smoothly past staging points"
          }
        },
        {
          "id": "s-curve-out",
          "label": "S-Curve Pull-Back",
          "cues": {
            "camera_movement": "S-Curve Glide",
            "camera_direction": "Sinuous S-shaped backward glide winding smoothly away from the subject"
          }
        }
      ]
    },
    {
      "id": "move-pendulum",
      "tab": "arcs-paths",
      "axes": ["x_lateral", "y_vertical"],
      "shortCode": "SWING",
      "label": "Pendulum Swing",
      "asset": "move-pendulum.gif",
      "says": "Rhythmic sweeping U-shaped pendulum arc swinging low past the subject.",
      "use": "Dreamlike beats, theatrical reveals, sweeping musical phrasing.",
      "defaultVariant": "pendulum",
      "variants": [
        {
          "id": "pendulum",
          "label": "Pendulum Swing",
          "cues": {
            "camera_movement": "Pendulum Swing",
            "camera_direction": "Sweeping pendulum arc swinging down and across in front of the subject"
          }
        }
      ]
    },
    {
      "id": "move-low-chase",
      "tab": "arcs-paths",
      "axes": ["x_lateral", "z_depth"],
      "shortCode": "CHASE",
      "label": "Low-Angle Chase",
      "asset": "move-low-chase.gif",
      "says": "Road-skimming pursuit sweeping tightly around a fast-moving subject.",
      "use": "Sprints, vehicle chases, high-adrenaline momentum shots.",
      "defaultVariant": "low-chase",
      "variants": [
        {
          "id": "low-chase",
          "label": "Low-Angle Chase",
          "cues": {
            "camera_movement": "Low-Angle Chase",
            "camera_direction": "Low aggressive chase sweeping tightly past and around the moving subject"
          },
          "rigPosition": "Low road-skimming vantage angled upward alongside subject"
        }
      ]
    },
    {
      "id": "move-pan",
      "tab": "head-rotation",
      "axes": ["yaw"],
      "shortCode": "PAN",
      "label": "Pan",
      "asset": "move-pan.gif",
      "says": "Fixed-axis horizontal rotation scanning across the set.",
      "use": "Following lateral motion or revealing an off-screen character.",
      "defaultVariant": "pan-left",
      "variants": [
        {
          "id": "pan-left",
          "label": "Pan Left",
          "cues": {
            "camera_movement": "Pan Left",
            "camera_direction": "Horizontal pivot left"
          }
        },
        {
          "id": "pan-right",
          "label": "Pan Right",
          "cues": {
            "camera_movement": "Pan Right",
            "camera_direction": "Horizontal pivot right"
          }
        }
      ]
    },
    {
      "id": "move-whip-pan",
      "tab": "head-rotation",
      "axes": ["yaw"],
      "shortCode": "WHIP",
      "label": "Whip-Pan",
      "asset": "move-whip-pan.gif",
      "says": "Ultra-fast horizontal snap pan with kinetic blur between targets.",
      "use": "Comedic snaps, combat strike redirections, energetic visual joins.",
      "defaultVariant": "whip-left",
      "variants": [
        {
          "id": "whip-left",
          "label": "Whip-pan Left",
          "cues": {
            "camera_movement": "Whip-pan",
            "camera_direction": "Rapid blurred horizontal whip-pan left"
          }
        },
        {
          "id": "whip-right",
          "label": "Whip-pan Right",
          "cues": {
            "camera_movement": "Whip-pan",
            "camera_direction": "Rapid blurred horizontal whip-pan right"
          }
        }
      ]
    },
    {
      "id": "move-tilt",
      "tab": "head-rotation",
      "axes": ["pitch"],
      "shortCode": "TILT",
      "label": "Tilt",
      "asset": "move-tilt.gif",
      "says": "Fixed-axis vertical pitch scanning upward or downward.",
      "use": "Revealing height, monumentality, or dropping from face to prop.",
      "defaultVariant": "tilt-up",
      "variants": [
        {
          "id": "tilt-up",
          "label": "Tilt Up",
          "cues": {
            "camera_movement": "Tilt Up",
            "camera_direction": "Vertical pivot upward"
          }
        },
        {
          "id": "tilt-down",
          "label": "Tilt Down",
          "cues": {
            "camera_movement": "Tilt Down",
            "camera_direction": "Vertical pivot downward"
          }
        }
      ]
    },
    {
      "id": "move-roll",
      "tab": "head-rotation",
      "axes": ["roll"],
      "shortCode": "ROLL",
      "label": "Dutch / Barrel Roll",
      "asset": "move-roll.gif",
      "says": "Rotation around the lens axis tilting or spinning the horizon.",
      "use": "Psychological unease, disorientation, zero-gravity or surreal impact.",
      "defaultVariant": "roll-cw",
      "variants": [
        {
          "id": "roll-cw",
          "label": "Roll Clockwise",
          "cues": {
            "camera_movement": "Roll Clockwise",
            "camera_direction": "Tilting Dutch roll rotating clockwise around the lens axis"
          }
        },
        {
          "id": "roll-ccw",
          "label": "Roll Counterclockwise",
          "cues": {
            "camera_movement": "Roll Counterclockwise",
            "camera_direction": "Tilting Dutch roll rotating counterclockwise around the lens axis"
          }
        },
        {
          "id": "barrel",
          "label": "Barrel roll",
          "cues": {
            "camera_movement": "Barrel roll",
            "camera_direction": "Continuous 360-degree barrel roll along the lens axis"
          }
        }
      ]
    },
    {
      "id": "move-zoom",
      "tab": "optical-rigs",
      "axes": ["zoom"],
      "shortCode": "ZOOM",
      "label": "Zoom / Crash Zoom",
      "asset": "move-zoom.gif",
      "says": "Optical focal change without moving the camera position.",
      "use": "Sudden shock beat, snap reaction, or gradual optical tightening.",
      "defaultVariant": "zoom-in",
      "variants": [
        {
          "id": "zoom-in",
          "label": "Zoom In",
          "cues": {
            "camera_movement": "Zoom In",
            "camera_direction": "Optically tighter onto subject"
          }
        },
        {
          "id": "zoom-out",
          "label": "Zoom Out",
          "cues": {
            "camera_movement": "Zoom Out",
            "camera_direction": "Optically wider to reveal space"
          }
        },
        {
          "id": "crash-zoom",
          "label": "Crash Zoom",
          "cues": {
            "camera_movement": "Crash Zoom",
            "camera_direction": "Rapid snap zoom onto focal point"
          }
        },
        {
          "id": "snap-zoom",
          "label": "Snap Zoom",
          "cues": {
            "camera_movement": "Snap Zoom",
            "camera_direction": "Instantaneous whip-tight focal snap punching onto the subject's expression or detail"
          }
        }
      ]
    },
    {
      "id": "move-dolly-zoom",
      "tab": "optical-rigs",
      "axes": ["z_depth", "zoom"],
      "shortCode": "Z-VERT",
      "label": "Dolly Zoom (Vertigo)",
      "asset": "move-dolly-zoom.gif",
      "says": "Simultaneous opposite dolly and zoom warping background space while subject holds scale.",
      "use": "Dread, sudden epiphany, world-shifting shock beats.",
      "defaultVariant": "dz-in",
      "variants": [
        {
          "id": "dz-in",
          "label": "Dolly Zoom In",
          "cues": {
            "camera_movement": "Dolly Zoom",
            "camera_direction": "Physical pull-back while optically zooming in, warping background depth as subject holds scale"
          }
        },
        {
          "id": "dz-out",
          "label": "Dolly Zoom Out",
          "cues": {
            "camera_movement": "Dolly Zoom",
            "camera_direction": "Physical push-in while optically zooming out, expanding background perspective"
          }
        }
      ]
    },
    {
      "id": "move-handheld",
      "tab": "optical-rigs",
      "axes": ["feel"],
      "shortCode": "HAND",
      "label": "Handheld / Shake",
      "asset": "move-handheld.gif",
      "says": "Organic unstabilized shoulder drift or impact vibration.",
      "use": "Documentary immediacy, uneasy tension, explosive physical impact.",
      "defaultVariant": "handheld",
      "variants": [
        {
          "id": "handheld",
          "label": "Handheld",
          "cues": {
            "camera_movement": "Handheld",
            "camera_direction": "Organic shoulder-mounted handheld drift"
          }
        },
        {
          "id": "shake-slight",
          "label": "Shake Slightly",
          "cues": {
            "camera_movement": "Shake Slightly",
            "camera_direction": "Subtle handheld micro-tremor"
          }
        },
        {
          "id": "shake-strong",
          "label": "Shake Strongly",
          "cues": {
            "camera_movement": "Shake Strongly",
            "camera_direction": "Intense impact camera jolt and vibration"
          }
        }
      ]
    },
    {
      "id": "move-pov",
      "tab": "optical-rigs",
      "axes": ["rig_attached"],
      "shortCode": "POV",
      "label": "First-Person / Rider POV",
      "asset": "move-pov.gif",
      "says": "Subjective eye-level view moving directly through the character's eyes.",
      "use": "Walking immersion, handlebar/cockpit rides, direct confrontation.",
      "defaultVariant": "pov",
      "variants": [
        {
          "id": "pov",
          "label": "POV",
          "cues": {
            "camera_movement": "POV",
            "camera_direction": "First-person subjective movement matching the viewer's head and stride"
          },
          "rigPosition": "First-person eye-level subjective vantage"
        },
        {
          "id": "rider-pov",
          "label": "Rider / Action POV",
          "cues": {
            "camera_movement": "POV",
            "camera_direction": "Forward-driving first-person action POV looking past hands or controls"
          },
          "rigPosition": "First-person eye-level subjective vantage"
        }
      ]
    },
    {
      "id": "move-selfie",
      "tab": "optical-rigs",
      "axes": ["rig_attached", "feel"],
      "shortCode": "SELF",
      "label": "Selfie Handheld",
      "asset": "move-selfie.gif",
      "says": "Arm's-length front-facing handheld rig moving with the subject.",
      "use": "Vlog immediacy, urgent walk-and-talk, personal direct-to-lens energy.",
      "defaultVariant": "selfie",
      "variants": [
        {
          "id": "selfie",
          "label": "Selfie Handheld",
          "cues": {
            "camera_movement": "Selfie Handheld",
            "camera_direction": "Arm's-length reverse-angle handheld tracking with the moving subject"
          },
          "rigPosition": "Arm's-length front-facing handheld vantage held by the subject"
        },
        {
          "id": "selfie-05x",
          "label": "0.5x Wide Selfie",
          "cues": {
            "camera_movement": "Wide Selfie Handheld",
            "camera_direction": "Ultra-wide 0.5x arm's-length handheld selfie exaggerating foreground face and sweeping surroundings"
          },
          "rigPosition": "Arm's-length ultra-wide 0.5x front-facing handheld vantage held by the subject"
        }
      ]
    },
    {
      "id": "move-mount-rig",
      "tab": "optical-rigs",
      "axes": ["rig_attached"],
      "shortCode": "RIG",
      "label": "Mount Rig / SnorriCam",
      "asset": "move-mount-rig.gif",
      "says": "Locked rig bolted to subject or vehicle so the world rushes past while they stay fixed in frame.",
      "use": "Panic sprints, motorcycle or car mounts, surreal detached intensity.",
      "defaultVariant": "mount",
      "variants": [
        {
          "id": "mount",
          "label": "Mount Rig (SnorriCam)",
          "cues": {
            "camera_movement": "Mount Rig",
            "camera_direction": "Locked-off rig fixed to the subject or vehicle while the background rushes past"
          },
          "rigPosition": "Camera mounted directly onto the subject or vehicle rig, locked relative to the subject"
        }
      ]
    }
  ]
};
