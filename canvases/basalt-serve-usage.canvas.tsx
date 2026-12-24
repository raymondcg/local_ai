import {
  BarChart,
  Callout,
  Grid,
  H1,
  H2,
  LineChart,
  Row,
  Stack,
  Stat,
  Table,
  Text,
} from "cursor/canvas";

const REQUEST_LABELS = [
  "1",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "20",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "40",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "60",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "80",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "100",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "120",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "140",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "160",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "",
  "180",
  "",
  "182",
];

const PROMPT_K = [
  101.9, 109.0, 113.9, 126.1, 134.4, 140.1, 145.4, 151.0, 154.5, 158.5, 160.7,
  161.3, 164.7, 166.8, 171.8, 172.8, 176.4, 178.9, 184.3, 185.3, 186.5, 188.0,
  189.5, 190.2, 192.4, 193.2, 194.4, 195.2, 197.5, 199.7, 200.2, 201.7, 203.6,
  204.4, 124.1, 125.3, 125.7, 127.6, 128.7, 131.9, 136.4, 138.3, 139.5, 139.7,
  140.3, 140.7, 141.3, 142.1, 2.9, 13.6, 0.8, 4.3, 103.4, 115.0, 117.6, 118.9,
  120.7, 125.5, 128.1, 130.7, 130.9, 131.6, 132.2, 133.7, 135.1, 136.5, 136.6,
  137.5, 140.6, 142.6, 143.4, 144.1, 145.3, 146.4, 148.4, 151.1, 153.1, 155.2,
  156.2, 157.4, 162.3, 163.1, 164.7, 166.5, 169.4, 170.3, 171.1, 170.7, 171.2,
  173.1, 175.1, 176.2, 177.1, 177.3, 177.7, 178.3, 181.8, 182.8, 183.7, 184.1,
  185.4, 185.9, 186.3, 186.8, 187.2, 187.6, 187.9, 188.1, 188.2, 188.4, 188.6,
  188.8, 189.5, 190.1, 190.8, 191.7, 192.2, 192.4, 127.0, 128.6, 129.0, 129.4,
  129.9, 131.0, 131.4, 132.0, 132.9, 133.5, 133.8, 135.3, 136.2, 136.6, 137.0,
  139.3, 139.7, 140.4, 140.5, 141.2, 141.4, 141.8, 142.0, 142.4, 143.0, 143.2,
  143.6, 143.9, 144.6, 145.3, 146.2, 146.8, 153.0, 153.3, 153.8, 154.5, 154.9,
  155.5, 155.9, 161.0, 161.3, 161.8, 162.9, 163.7, 163.8, 163.9, 164.2, 164.4,
  164.9, 165.3, 166.1, 166.5, 166.9, 167.7, 168.0, 168.7, 169.4, 170.1, 104.3,
  105.0, 105.8, 106.6, 107.2, 107.6,
];

const GENERATED = [
  587, 841, 74, 171, 99, 300, 98, 144, 97, 124, 163, 147, 122, 89, 177, 150, 178,
  192, 170, 170, 194, 89, 109, 109, 185, 179, 192, 215, 63, 178, 212, 231, 233,
  3908, 1887, 104, 1650, 88, 3338, 2850, 267, 288, 107, 85, 251, 46, 5956, 1459,
  69, 6664, 319, 98, 3631, 1082, 747, 2895, 319, 430, 236, 61, 61, 2680, 116,
  262, 90, 345, 140, 184, 90, 308, 2169, 278, 204, 124, 193, 206, 92, 525, 327,
  206, 192, 960, 120, 2848, 841, 223, 88, 601, 179, 233, 153, 91, 194, 325, 507,
  181, 118, 847, 333, 108, 68, 360, 461, 350, 311, 87, 213, 87, 60, 91, 216, 83,
  574, 102, 78, 479, 411, 57, 63, 140, 376, 359, 63, 409, 114, 68, 68, 235, 191,
  89, 329, 400, 128, 329, 128, 82, 86, 82, 350, 64, 90, 91, 186, 374, 279, 102,
  553, 192, 331, 156, 76, 406, 581, 89, 489, 393, 158, 174, 137, 277, 272, 70,
  57, 75, 386, 230, 248, 434, 202, 242, 362, 172, 258, 213, 460, 729, 689, 383,
  309, 116, 113, 457,
];

const DECODE_TPS = [
  661.7, 651.6, 883.7, 645.8, 766.2, 598.0, 698.0, 636.3, 911.5, 698.8, 690.9,
  922.2, 653.9, 704.3, 521.7, 724.5, 818.1, 497.7, 567.4, 771.7, 681.3, 776.6,
  708.9, 587.5, 770.4, 706.6, 703.2, 721.7, 703.1, 625.6, 797.7, 649.7, 726.6,
  435.9, 501.5, 811.0, 455.9, 830.4, 470.3, 542.8, 824.7, 844.6, 662.4, 834.5,
  643.4, 836.6, 540.2, 514.4, 566.6, 620.4, 520.7, 447.5, 536.6, 576.1, 575.9,
  483.4, 768.8, 725.1, 727.8, 573.4, 783.9, 531.5, 664.8, 717.2, 856.3, 460.4,
  589.0, 655.8, 904.8, 582.6, 458.9, 488.2, 634.4, 685.2, 751.5, 606.2, 653.8,
  564.1, 768.1, 573.6, 797.5, 462.1, 740.0, 610.7, 540.0, 472.9, 555.0, 653.4,
  966.0, 654.7, 963.5, 935.8, 852.6, 1077.0, 702.9, 851.5, 663.0, 900.5, 848.0,
  598.6, 742.1, 925.0, 935.5, 713.7, 778.7, 749.9, 744.6, 841.7, 664.8, 883.2,
  1102.1, 564.7, 954.9, 594.9, 713.1, 807.3, 504.4, 719.4, 838.2, 578.7, 749.7,
  869.7, 904.3, 956.0, 581.3, 668.6, 930.3, 620.2, 627.3, 811.8, 713.3, 955.3,
  584.6, 732.0, 694.2, 699.2, 606.1, 614.6, 632.5, 891.6, 917.7, 939.0, 743.2,
  910.1, 605.9, 718.7, 837.9, 541.8, 788.3, 530.8, 780.2, 949.6, 895.8, 905.0,
  1025.3, 1015.3, 899.6, 775.4, 666.4, 681.3, 982.9, 598.1, 610.1, 676.3, 507.0,
  819.1, 570.3, 575.0, 801.5, 546.6, 765.1, 435.0, 587.4, 574.1, 1045.9, 585.9,
  661.3, 750.9, 841.5, 891.2, 994.3, 606.5,
];

export default function BasaltServeUsage() {
  return (
    <Stack gap={20}>
      <Stack gap={6}>
        <H1>Basalt agent serve usage</H1>
        <Text tone="secondary">
          Desktop Qwen4-35B-A3B NVFP4 · 20 Dec 16:21 to 21 Dec 20:55 local · 182
          completed requests from the LAN serve session
        </Text>
      </Stack>

      <Row gap={24} wrap>
        <Stat value="182" label="Requests" />
        <Stat value="82,711" label="Tokens generated" />
        <Stat value="95.1%" label="Prompt cache hit" tone="success" />
        <Stat value="703 t/s" label="Median decode speed" />
        <Stat value="3.2 min" label="GPU infer time" />
      </Row>

      <Callout tone="info" title="Agent pattern">
        Most turns reused a long KV prefix.         Median prompt was 153,554 tokens.
        Of 27.7M prompt tokens across the session, 1.36M were newly read.
        Decode stayed around 590 t/s overall; long replies of 1,000+ tokens
        slowed to a 523 t/s median.
      </Callout>

      <Stack gap={8}>
        <H2>Prompt context by request</H2>
        <Text tone="secondary" size="small">
          Prompt tokens (thousands) at the end of each completed request.
          Drops mark a new conversation or a cold cache miss.
        </Text>
        <LineChart
          categories={REQUEST_LABELS}
          series={[{ name: "Prompt tokens (k)", data: PROMPT_K, tone: "info" }]}
          height={240}
          valueSuffix="k"
          referenceLines={[{ value: 262.1, label: "262k ctx", tone: "warning" }]}
        />
        <Text tone="tertiary" size="small">
          Source: Basalt engine.log request lines · request index 1–182 · y-axis
          is prompt size in thousands of tokens
        </Text>
      </Stack>

      <Grid columns={2} gap={16}>
        <Stack gap={8}>
          <H2>Generated tokens by request</H2>
          <Text tone="secondary" size="small">
            Output length per completed request. Tool-call turns stay short;
            answer turns spike above 1,000 tokens.
          </Text>
          <LineChart
            categories={REQUEST_LABELS}
            series={[
              { name: "Generated tokens", data: GENERATED, tone: "neutral" },
            ]}
            height={220}
          />
          <Text tone="tertiary" size="small">
            Source: engine.log · generated token count per request
          </Text>
        </Stack>
        <Stack gap={8}>
          <H2>Decode throughput by request</H2>
          <Text tone="secondary" size="small">
            Generation tokens per second. Short cached turns often exceed 800
            t/s; multi-thousand-token replies sit nearer 450–550 t/s.
          </Text>
          <LineChart
            categories={REQUEST_LABELS}
            series={[
              { name: "Decode tok/s", data: DECODE_TPS, tone: "success" },
            ]}
            height={220}
            beginAtZero={false}
            referenceLines={[{ value: 703, label: "median", tone: "neutral" }]}
          />
          <Text tone="tertiary" size="small">
            Source: engine.log · decode tok/s · axis starts at the data range
          </Text>
        </Stack>
      </Grid>

      <Grid columns={2} gap={16}>
        <Stack gap={8}>
          <H2>Reply-length mix</H2>
          <BarChart
            categories={["<100", "100–249", "250–499", "500–999", "1,000+"]}
            series={[
              {
                name: "Requests",
                data: [43, 68, 43, 14, 14],
              },
            ]}
            height={200}
            showValues
          />
          <Text tone="tertiary" size="small">
            Source: engine.log · count of requests by generated-token bucket.
            The 14 replies of 1,000+ tokens produced 52% of all output.
          </Text>
        </Stack>
        <Stack gap={8}>
          <H2>Median decode speed by reply length</H2>
          <BarChart
            categories={["<100", "100–249", "250–499", "500–999", "1,000+"]}
            series={[
              {
                name: "Median decode tok/s",
                data: [766.2, 683.2, 765.1, 657.3, 523.0],
                tone: "success",
              },
            ]}
            height={200}
            valueSuffix=" t/s"
            showValues
          />
          <Text tone="tertiary" size="small">
            Source: engine.log · median generation tok/s in each generated-token
            bucket
          </Text>
        </Stack>
      </Grid>

      <Stack gap={8}>
        <H2>Active bursts</H2>
        <Text tone="secondary" size="small">
          Clusters of requests separated by at least two minutes of idle time.
          The server stayed up about 28.6 hours while inference totaled 3.2
          minutes.
        </Text>
        <Table
          headers={[
            "Window",
            "Requests",
            "Generated",
            "Peak prompt",
            "Wall time",
            "Infer time",
          ]}
          columnAlign={["left", "right", "right", "right", "right", "right"]}
          rows={[
            ["20 Dec 16:21–16:23", "52", "35,716", "204,411", "2.4 min", "83 s"],
            ["21 Dec 19:31–19:33", "19", "15,846", "143,352", "1.9 min", "39 s"],
            ["21 Dec 20:43–20:44", "14", "7,116", "169,410", "0.6 min", "18 s"],
            ["21 Dec 20:49–20:51", "91", "21,966", "192,406", "2.5 min", "46 s"],
            ["21 Dec 20:54–20:55", "6", "2,067", "107,609", "0.4 min", "7 s"],
          ]}
        />
      </Stack>
    </Stack>
  );
}
