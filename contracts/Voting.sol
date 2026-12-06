
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

contract AetherVote {

    address public admin;

    struct Election {
        string name;
        bool active;
        uint256 ballotCount;
    }

    struct Candidate {
        uint256 id;
        string name;
        uint256 encryptedVoteCount;
    }

    mapping(uint256 => Election) public elections;

    mapping(uint256 => Candidate[]) private candidates;

    // Election ID => voter nullifier => already submitted
    mapping(uint256 => mapping(bytes32 => bool)) public hasSubmitted;

    // Election ID => encrypted ballot commitments
    mapping(uint256 => bytes32[]) private ballots;

    uint256 public electionCount;

    event ElectionCreated(
        uint256 indexed electionId,
        string name
    );

    event CandidateAdded(
        uint256 indexed electionId,
        uint256 candidateId,
        string name
    );

    event BallotSubmitted(
        uint256 indexed electionId,
        bytes32 indexed commitment
    );

    modifier onlyAdmin() {
        require(msg.sender == admin, "Admin only");
        _;
    }

    constructor() {
        admin = msg.sender;
    }

    function createElection(
        string memory _name
    ) public onlyAdmin {

        require(bytes(_name).length > 0, "Name required");

        electionCount++;

        elections[electionCount] = Election({
            name: _name,
            active: true,
            ballotCount: 0
        });

        emit ElectionCreated(electionCount, _name);
    }

    function addCandidate(
        uint256 _electionId,
        string memory _name
    ) public onlyAdmin {

        require(
            elections[_electionId].active,
            "Invalid or inactive election"
        );

        require(bytes(_name).length > 0, "Name required");

        uint256 candidateId =
            candidates[_electionId].length + 1;

        candidates[_electionId].push(
            Candidate({
                id: candidateId,
                name: _name,
                encryptedVoteCount: 0
            })
        );

        emit CandidateAdded(
            _electionId,
            candidateId,
            _name
        );
    }

    function getCandidates(
        uint256 _electionId
    ) public view returns (Candidate[] memory) {

        return candidates[_electionId];
    }

    function submitEncryptedBallot(
        uint256 _electionId,
        bytes32 _voterNullifier,
        bytes32 _encryptedBallotCommitment
    ) public {

        require(
            elections[_electionId].active,
            "Election is not active"
        );

        require(
            candidates[_electionId].length > 0,
            "No candidates available"
        );

        require(
            _voterNullifier != bytes32(0),
            "Invalid voter nullifier"
        );

        require(
            _encryptedBallotCommitment != bytes32(0),
            "Invalid ballot commitment"
        );

        require(
            !hasSubmitted[_electionId][_voterNullifier],
            "Already voted"
        );

        hasSubmitted[_electionId][_voterNullifier] = true;

        ballots[_electionId].push(
            _encryptedBallotCommitment
        );

        elections[_electionId].ballotCount++;

        emit BallotSubmitted(
            _electionId,
            _encryptedBallotCommitment
        );
    }

    function getBallotCount(
        uint256 _electionId
    ) public view returns (uint256) {

        return elections[_electionId].ballotCount;
    }

    function closeElection(
        uint256 _electionId
    ) public onlyAdmin {

        require(
            elections[_electionId].active,
            "Election already closed"
        );

        elections[_electionId].active = false;
    }

    function getBallotCommitments(
        uint256 _electionId
    ) public view onlyAdmin returns (bytes32[] memory) {

        return ballots[_electionId];
    }
}
