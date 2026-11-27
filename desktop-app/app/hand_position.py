from __future__ import annotations
from dataclasses import dataclass
import math
from typing import Mapping, Sequence

WRIST = 0
INDEX_MCP, MIDDLE_MCP, PINKY_MCP = 5, 9, 17
FINGER_TIPS = (8, 12, 16, 20)  # bez kciuka, którego położenie jest najmniej stabilne

# Kolejność kątów wysyłanych do modelu manipulatora.
ANGLE_NAMES = (
    "base",        # 1 - obrót ramienia w lewo / prawo (poziome położenie dłoni)
    "shoulder",    # 2-4 - pozycja nadgarstka liczona kinematyką odwrotną: dłoń w górę kadru = sięganie
    "elbow",       #       do przodu, dłoń bliżej kamery = uniesienie ramienia; przegub 4 utrzymuje
    "wrist",       #       chwytak zawsze poziomo. Pozycja startowa = 90° dla przegubów 2-4.
    "gripper_roll",  # 5 - przechył chwytaka lewo / prawo (przechył dłoni)
    "grip",        # 6 - otwarcie chwytaka (0 = dłoń zamknięta, 180 = dłoń otwarta)
)

@dataclass(frozen=True)
class HandPosition:
    center_pixels: tuple[float, float, float]
    relative_landmarks: tuple[tuple[float, float, float], ...]
    orientation_degrees: tuple[float, float, float]
    palm_normal: tuple[float, float, float] = (0.0, 0.0, 0.0)
    palm_forward: tuple[float, float, float] = (0.0, -1.0, 0.0)

class HandPositionCalculator:
    PALM_INDICES = (0, 5, 9, 13, 17)
    # Zakresy wejściowe mapowane liniowo na 0-180°. Zamiana kolejności odwraca kierunek.
    DEFAULT_RANGES = {
        "base": (0.15, 0.85),         # x środka dłoni / szerokość kadru
        "grip": (1.0, 1.9),           # odległość opuszków od nadgarstka / rozmiar dłoni
    }

    CALIBRATION_SAMPLES = 10

    # Geometria ramienia z modelu Unity (gotowe_ramie.prefab): przeguby 2-4 obracają się wokół
    # wspólnej osi X, więc ramię porusza się w jednej płaszczyźnie. Kąty mierzone od pionu.
    UPPER_ARM_LENGTH = 0.685    # Joint2 -> Joint3
    FOREARM_LENGTH = 0.517      # Joint3 -> Joint4 (nadgarstek)
    REST_JOINT_ANGLES = (19.37, 82.45, -69.43)  # obroty spoczynkowe Joint2, Joint3, Joint4

    # Czułość: przesunięcie nadgarstka (jednostki modelu) na ruch dłoni względem pozycji startowej.
    REACH_PER_FRAME = 1.3       # na całą wysokość kadru w górę (ujemna wartość odwraca kierunek)
    HEIGHT_PER_OCTAVE = 1.0     # na 2x bliżej kamery (ujemna wartość odwraca kierunek)

    # Kąt 4 utrzymuje chwytak poziomo, równolegle do podłoża. W pozycji spoczynkowej modelu chwytak jest
    # skierowany sum(REST_JOINT_ANGLES) = 32.4° od pionu; brakujące 57.6° do poziomu dodaje w Unity
    # angleOffset przegubu 4, dzięki czemu tutaj kąt 90° nadal oznacza pozycję startową.

    # Przechył chwytaka (kąt 5): przechył dłoni o GRIPPER_ROLL_INPUT° daje maksymalny obrót GRIPPER_ROLL_LIMIT°.
    GRIPPER_ROLL_INPUT = 60.0
    GRIPPER_ROLL_LIMIT = 30.0

    def __init__(self, input_ranges: Mapping[str, tuple[float, float]] | None = None):
        self.ranges = self.DEFAULT_RANGES.copy()
        if input_ranges is not None:
            self.ranges.update(input_ranges)
        self.reset_calibration()

    def reset_calibration(self) -> None:
        """Bieżące położenie dłoni stanie się pozycją startową (kąty 2-5 = 90°)."""
        self._reference_samples: list[tuple[float, float, float, tuple[float, float, float]]] = []

    def _relative_to_reference(
        self, height: float, hand_size: float, roll: float, normal: tuple[float, float, float]
    ) -> tuple[float, float, float, tuple[float, float, float]]:
        """Zwraca wartości startowe: (wysokość w kadrze, rozmiar dłoni, przechył, normalna dłoni)."""
        if len(self._reference_samples) < self.CALIBRATION_SAMPLES:
            self._reference_samples.append((height, hand_size, roll, normal))
        samples = self._reference_samples
        count = len(samples)
        reference_height = sum(sample[0] for sample in samples) / count
        reference_size = sum(sample[1] for sample in samples) / count
        # Średnia kątów przez wektory - odporna na przejście przez ±180°.
        reference_roll = math.degrees(math.atan2(
            sum(math.sin(math.radians(sample[2])) for sample in samples),
            sum(math.cos(math.radians(sample[2])) for sample in samples),
        ))
        reference_normal = self._normalize(tuple(sum(sample[3][axis] for sample in samples) for axis in range(3)))
        return reference_height, reference_size, reference_roll, reference_normal

    def _gripper_roll_angle(self, hand_roll: float) -> float:
        roll = hand_roll * self.GRIPPER_ROLL_LIMIT / self.GRIPPER_ROLL_INPUT
        return 90.0 + max(-self.GRIPPER_ROLL_LIMIT, min(self.GRIPPER_ROLL_LIMIT, roll))

    def _gripper_roll(self, position: HandPosition, reference_roll: float,
                      reference_normal: tuple[float, float, float]) -> float:
        """Przechył dłoni względem pozycji startowej (stopnie, dodatni = w prawo).

        Suma dwóch niezależnych ruchów: przechylenia dłoni w płaszczyźnie obrazu oraz obrotu dłoni
        wokół jej osi (jak przy przekręcaniu klucza), mierzonego zmianą normalnej wnętrza dłoni.
        """
        _, _, roll = position.orientation_degrees
        tilt = (roll - reference_roll + 180.0) % 360.0 - 180.0

        forward, normal = position.palm_forward, position.palm_normal
        cross = (
            reference_normal[1] * normal[2] - reference_normal[2] * normal[1],
            reference_normal[2] * normal[0] - reference_normal[0] * normal[2],
            reference_normal[0] * normal[1] - reference_normal[1] * normal[0],
        )
        twist = math.degrees(math.atan2(
            sum(forward[i] * cross[i] for i in range(3)),
            sum(reference_normal[i] * normal[i] for i in range(3)),
        ))
        return tilt + twist

    def calculate_position(self, landmarks: Sequence[object], frame_width: int, frame_height: int) -> HandPosition:
        if len(landmarks) < 21:
            raise ValueError("Expected 21 landmarks for a hand, got {}".format(len(landmarks)))
        if frame_width <= 0 or frame_height <= 0:
            raise ValueError("Frame width and height must be positive integers.")

        points = tuple((
            float(point.x) * frame_width,
            float(point.y) * frame_height,
            float(point.z) * frame_width
        ) for point in landmarks)

        center = tuple(sum(points[index][axis] for index in self.PALM_INDICES) / len(self.PALM_INDICES) for axis in range(3))

        relative = tuple((x - center[0], y - center[1], z - center[2]) for x, y, z in points)

        orientation, normal, forward = self._calculate_orientation(points)
        return HandPosition(center, relative, orientation, normal, forward)

    def pixels_to_angles(
        self, position: HandPosition, frame_width: int, frame_height: int
    ) -> list[float]:
        if frame_width <= 0 or frame_height <= 0:
            raise ValueError("Wymiary obrazu muszą być dodatnie.")

        x, y, _ = position.center_pixels
        _, _, roll = position.orientation_degrees
        points = position.relative_landmarks

        # Rozmiar dłoni w 3D słabo zależy od jej obrotu, a rośnie, gdy dłoń zbliża się do kamery (oś z).
        palm_size = self._palm_size(points)
        # Wartości względne (0-1), niezależne od rozdzielczości obrazu.
        height, hand_size = y / frame_height, palm_size / frame_width
        # Wartości z pozycji startowej - ruch dłoni mierzony jest względem nich.
        ref_height, ref_size, ref_roll, ref_normal = self._relative_to_reference(
            height, hand_size, roll, position.palm_normal)
        # Dodatnie, gdy dłoń jest wyżej niż na starcie (oś y obrazu rośnie w dół).
        rise = ref_height - height
        # Liczba podwojeń rozmiaru dłoni: dodatnia, gdy dłoń jest bliżej kamery niż na starcie.
        depth = math.log2(hand_size / ref_size) if ref_size > 1e-9 and hand_size > 1e-9 else 0.0
        # Przesunięcie nadgarstka: ruch w górę kadru = do przodu, zbliżenie do kamery = w górę.
        shoulder, elbow, wrist = self._arm_angles(rise * self.REACH_PER_FRAME, depth * self.HEIGHT_PER_OCTAVE)
        values = {
            # Obrót podstawy z położenia dłoni w poziomie kadru (bez odniesienia do pozycji startowej).
            "base": self._map_to_angle(x / frame_width, *self.ranges["base"]),
            "shoulder": shoulder,
            "elbow": elbow,
            "wrist": wrist,
            # Przechył chwytaka ze zmiany przechyłu i obrotu dłoni względem pozycji startowej.
            "gripper_roll": self._gripper_roll_angle(self._gripper_roll(position, ref_roll, ref_normal)),
            # Otwarcie chwytaka z rozwarcia palców (0 = pięść, 180 = otwarta dłoń).
            "grip": self._map_to_angle(self._openness(points, palm_size), *self.ranges["grip"]),
        }
        # Kąty w kolejności oczekiwanej przez model w Unity.
        return [round(values[name], 2) for name in ANGLE_NAMES]

    def _arm_angles(self, reach_offset: float, height_offset: float) -> tuple[float, float, float]:
        """Kinematyka odwrotna dla przegubów 2-4.

        Przesuwa nadgarstek o (reach_offset do przodu, height_offset w górę) względem pozycji spoczynkowej
        modelu i zwraca kąty 0-180°, gdzie 90° oznacza pozycję spoczynkową danego przegubu.
        """
        l1, l2 = self.UPPER_ARM_LENGTH, self.FOREARM_LENGTH
        rest_shoulder, rest_elbow, _ = (math.radians(angle) for angle in self.REST_JOINT_ANGLES)

        # Pozycja nadgarstka w spoczynku: (do przodu, w górę) względem Joint2.
        rest_forearm = rest_shoulder + rest_elbow
        reach = l1 * math.sin(rest_shoulder) + l2 * math.sin(rest_forearm) + reach_offset
        height = l1 * math.cos(rest_shoulder) + l2 * math.cos(rest_forearm) + height_offset

        # Punkt poza zasięgiem zostaje przyciągnięty do granicy przestrzeni roboczej.
        distance = math.hypot(reach, height)
        min_distance, max_distance = abs(l1 - l2) + 1e-3, l1 + l2 - 1e-3
        if distance < 1e-9:
            reach, height, distance = 0.0, min_distance, min_distance
        clamped = min(max(distance, min_distance), max_distance)
        reach, height = reach * clamped / distance, height * clamped / distance

        cos_elbow = (clamped ** 2 - l1 ** 2 - l2 ** 2) / (2 * l1 * l2)
        elbow = math.acos(max(-1.0, min(1.0, cos_elbow)))  # zgięcie w tę samą stronę co w modelu
        shoulder = math.atan2(reach, height) - math.atan2(l2 * math.sin(elbow), l1 + l2 * math.cos(elbow))

        shoulder_delta = math.degrees(shoulder - rest_shoulder)
        elbow_delta = math.degrees(elbow - rest_elbow)
        # Nadgarstek kompensuje obrót ramienia i przedramienia - chwytak pozostaje poziomo.
        wrist_delta = -(shoulder_delta + elbow_delta)
        return tuple(round(self._clamp_angle(90.0 + delta), 2) for delta in (shoulder_delta, elbow_delta, wrist_delta))

    @staticmethod
    def _palm_size(points: Sequence[tuple[float, float, float]]) -> float:
        return (math.dist(points[WRIST], points[MIDDLE_MCP]) + math.dist(points[INDEX_MCP], points[PINKY_MCP])) / 2

    @staticmethod
    def _openness(points: Sequence[tuple[float, float, float]], palm_size: float) -> float:
        # Zaciśnięta pięść daje ok. 1.0, wyprostowane palce ok. 2.0 - niezależnie od odległości od kamery.
        if palm_size < 1e-9:
            return 0.0
        reach = sum(math.dist(points[tip], points[WRIST]) for tip in FINGER_TIPS) / len(FINGER_TIPS)
        return reach / palm_size

    @staticmethod
    def _clamp_angle(angle: float) -> float:
        return max(0.0, min(180.0, angle))

    @staticmethod
    def _map_to_angle(value: float, minimum: float, maximum: float) -> float:
        if math.isclose(minimum, maximum):
            raise ValueError("Zakres kalibracji nie może mieć zerowej długości.")
        ratio = (value - minimum) / (maximum - minimum)
        return max(0.0, min(180.0, ratio * 180.0))

    @staticmethod
    def _calculate_orientation(
        points: Sequence[tuple[float, float, float]]
    ) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
        wrist, index_base, middle_base, pinky_base = (
            points[WRIST], points[INDEX_MCP], points[MIDDLE_MCP], points[PINKY_MCP]
        )
        across = HandPositionCalculator._normalize(
            tuple(index_base[i] - pinky_base[i] for i in range(3))
        )
        forward = HandPositionCalculator._normalize(
            tuple(middle_base[i] - wrist[i] for i in range(3))
        )
        normal = HandPositionCalculator._normalize((
            across[1] * forward[2] - across[2] * forward[1],
            across[2] * forward[0] - across[0] * forward[2],
            across[0] * forward[1] - across[1] * forward[0],
        ))

        yaw = math.degrees(math.atan2(normal[0], normal[2]))
        # Pochylenie: palce w stronę kamery (mniejsze z) dają dodatni kąt, niezależnie od tego, która to dłoń.
        pitch = math.degrees(math.atan2(-forward[2], math.hypot(forward[0], forward[1])))
        # Przechył w płaszczyźnie obrazu: 0° gdy palce wskazują w górę.
        roll = math.degrees(math.atan2(forward[0], -forward[1]))
        return (yaw, pitch, roll), normal, forward

    @staticmethod
    def _normalize(vector: tuple[float, float, float]) -> tuple[float, float, float]:
        length = math.sqrt(sum(value * value for value in vector))
        if length < 1e-9:
            return 0.0, 0.0, 0.0
        return tuple(value / length for value in vector)
