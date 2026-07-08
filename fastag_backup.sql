--
-- PostgreSQL database dump
--

\restrict byn8oRYNN8ShnKh1cK5vi44PC8d5x2toURub9a1FapD70bEp4LgCjs0chVPeEXu

-- Dumped from database version 16.14 (Homebrew)
-- Dumped by pg_dump version 16.14 (Homebrew)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: fastags; Type: TABLE; Schema: public; Owner: tusharmendiratta
--

CREATE TABLE public.fastags (
    tag_id integer NOT NULL,
    fastag_number character varying(50) NOT NULL,
    vehicle_id integer,
    balance numeric(10,2),
    status character varying(20) DEFAULT 'ACTIVE'::character varying
);


ALTER TABLE public.fastags OWNER TO tusharmendiratta;

--
-- Name: fastags_tag_id_seq; Type: SEQUENCE; Schema: public; Owner: tusharmendiratta
--

CREATE SEQUENCE public.fastags_tag_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.fastags_tag_id_seq OWNER TO tusharmendiratta;

--
-- Name: fastags_tag_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: tusharmendiratta
--

ALTER SEQUENCE public.fastags_tag_id_seq OWNED BY public.fastags.tag_id;


--
-- Name: transactions; Type: TABLE; Schema: public; Owner: tusharmendiratta
--

CREATE TABLE public.transactions (
    transaction_id integer NOT NULL,
    vehicle_id integer,
    amount numeric(10,2),
    transaction_time timestamp without time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.transactions OWNER TO tusharmendiratta;

--
-- Name: transactions_transaction_id_seq; Type: SEQUENCE; Schema: public; Owner: tusharmendiratta
--

CREATE SEQUENCE public.transactions_transaction_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.transactions_transaction_id_seq OWNER TO tusharmendiratta;

--
-- Name: transactions_transaction_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: tusharmendiratta
--

ALTER SEQUENCE public.transactions_transaction_id_seq OWNED BY public.transactions.transaction_id;


--
-- Name: vehicles; Type: TABLE; Schema: public; Owner: tusharmendiratta
--

CREATE TABLE public.vehicles (
    vehicle_id integer NOT NULL,
    plate_number character varying(20) NOT NULL,
    owner_name character varying(100),
    vehicle_type character varying(50),
    brand character varying(50),
    model character varying(50),
    color character varying(30),
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.vehicles OWNER TO tusharmendiratta;

--
-- Name: vehicles_vehicle_id_seq; Type: SEQUENCE; Schema: public; Owner: tusharmendiratta
--

CREATE SEQUENCE public.vehicles_vehicle_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.vehicles_vehicle_id_seq OWNER TO tusharmendiratta;

--
-- Name: vehicles_vehicle_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: tusharmendiratta
--

ALTER SEQUENCE public.vehicles_vehicle_id_seq OWNED BY public.vehicles.vehicle_id;


--
-- Name: violations; Type: TABLE; Schema: public; Owner: tusharmendiratta
--

CREATE TABLE public.violations (
    violation_id integer NOT NULL,
    vehicle_id integer,
    reason text,
    status character varying(20) DEFAULT 'PENDING'::character varying,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.violations OWNER TO tusharmendiratta;

--
-- Name: violations_violation_id_seq; Type: SEQUENCE; Schema: public; Owner: tusharmendiratta
--

CREATE SEQUENCE public.violations_violation_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.violations_violation_id_seq OWNER TO tusharmendiratta;

--
-- Name: violations_violation_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: tusharmendiratta
--

ALTER SEQUENCE public.violations_violation_id_seq OWNED BY public.violations.violation_id;


--
-- Name: fastags tag_id; Type: DEFAULT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.fastags ALTER COLUMN tag_id SET DEFAULT nextval('public.fastags_tag_id_seq'::regclass);


--
-- Name: transactions transaction_id; Type: DEFAULT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.transactions ALTER COLUMN transaction_id SET DEFAULT nextval('public.transactions_transaction_id_seq'::regclass);


--
-- Name: vehicles vehicle_id; Type: DEFAULT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.vehicles ALTER COLUMN vehicle_id SET DEFAULT nextval('public.vehicles_vehicle_id_seq'::regclass);


--
-- Name: violations violation_id; Type: DEFAULT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.violations ALTER COLUMN violation_id SET DEFAULT nextval('public.violations_violation_id_seq'::regclass);


--
-- Data for Name: fastags; Type: TABLE DATA; Schema: public; Owner: tusharmendiratta
--

COPY public.fastags (tag_id, fastag_number, vehicle_id, balance, status) FROM stdin;
1	FT0001	1	10.00	ACTIVE
2	FT0002	4	536.00	ACTIVE
\.


--
-- Data for Name: transactions; Type: TABLE DATA; Schema: public; Owner: tusharmendiratta
--

COPY public.transactions (transaction_id, vehicle_id, amount, transaction_time) FROM stdin;
1	1	22.00	2026-06-22 22:58:52.947899
2	1	90.00	2026-06-22 23:00:11.133033
3	1	378.00	2026-06-22 23:00:36.397931
4	4	50.00	2026-06-30 17:38:36.584108
5	4	50.00	2026-06-30 18:21:50.909154
6	4	50.00	2026-06-30 18:35:44.793785
7	4	50.00	2026-07-01 11:13:24.811719
8	4	50.00	2026-07-01 11:44:16.592912
9	4	50.00	2026-07-01 11:44:17.164487
10	4	50.00	2026-07-01 11:45:01.926877
11	4	50.00	2026-07-01 11:45:30.604335
12	4	64.00	2026-07-01 20:25:42.130268
\.


--
-- Data for Name: vehicles; Type: TABLE DATA; Schema: public; Owner: tusharmendiratta
--

COPY public.vehicles (vehicle_id, plate_number, owner_name, vehicle_type, brand, model, color, created_at) FROM stdin;
1	DL3CAB1234	Tushar	SUV	Toyota	Fortuner	Black	2026-06-22 15:14:24.65493
2	HR 51 S 6666	Mahadev Enterprises	SUV	Mahindra	Scorpio N	Black	2026-06-22 17:22:52.64252
4	MH02FE4978	Test User	Car	Honda	City	White	2026-06-26 11:21:27.514677
\.


--
-- Data for Name: violations; Type: TABLE DATA; Schema: public; Owner: tusharmendiratta
--

COPY public.violations (violation_id, vehicle_id, reason, status, created_at) FROM stdin;
1	1	Insufficient Balance	PENDING	2026-06-22 23:09:08.991294
\.


--
-- Name: fastags_tag_id_seq; Type: SEQUENCE SET; Schema: public; Owner: tusharmendiratta
--

SELECT pg_catalog.setval('public.fastags_tag_id_seq', 2, true);


--
-- Name: transactions_transaction_id_seq; Type: SEQUENCE SET; Schema: public; Owner: tusharmendiratta
--

SELECT pg_catalog.setval('public.transactions_transaction_id_seq', 12, true);


--
-- Name: vehicles_vehicle_id_seq; Type: SEQUENCE SET; Schema: public; Owner: tusharmendiratta
--

SELECT pg_catalog.setval('public.vehicles_vehicle_id_seq', 4, true);


--
-- Name: violations_violation_id_seq; Type: SEQUENCE SET; Schema: public; Owner: tusharmendiratta
--

SELECT pg_catalog.setval('public.violations_violation_id_seq', 1, true);


--
-- Name: fastags fastags_fastag_number_key; Type: CONSTRAINT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.fastags
    ADD CONSTRAINT fastags_fastag_number_key UNIQUE (fastag_number);


--
-- Name: fastags fastags_pkey; Type: CONSTRAINT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.fastags
    ADD CONSTRAINT fastags_pkey PRIMARY KEY (tag_id);


--
-- Name: transactions transactions_pkey; Type: CONSTRAINT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.transactions
    ADD CONSTRAINT transactions_pkey PRIMARY KEY (transaction_id);


--
-- Name: vehicles vehicles_pkey; Type: CONSTRAINT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.vehicles
    ADD CONSTRAINT vehicles_pkey PRIMARY KEY (vehicle_id);


--
-- Name: vehicles vehicles_plate_number_key; Type: CONSTRAINT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.vehicles
    ADD CONSTRAINT vehicles_plate_number_key UNIQUE (plate_number);


--
-- Name: violations violations_pkey; Type: CONSTRAINT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.violations
    ADD CONSTRAINT violations_pkey PRIMARY KEY (violation_id);


--
-- Name: fastags fastags_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.fastags
    ADD CONSTRAINT fastags_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.vehicles(vehicle_id);


--
-- Name: transactions transactions_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.transactions
    ADD CONSTRAINT transactions_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.vehicles(vehicle_id);


--
-- Name: violations violations_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: tusharmendiratta
--

ALTER TABLE ONLY public.violations
    ADD CONSTRAINT violations_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.vehicles(vehicle_id);


--
-- PostgreSQL database dump complete
--

\unrestrict byn8oRYNN8ShnKh1cK5vi44PC8d5x2toURub9a1FapD70bEp4LgCjs0chVPeEXu

